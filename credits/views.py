import json
import re
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ClearedCredit, Credit
from .serializers import ClearedCreditSerializer, CreditSerializer


def credits_view(request):
    return render(request, "credits/credits.html")


SOURCE_LABELS = {
    "local": "Local Milling",
    "school": "School Milling",
    "bales": "Bales Sales",
}


def parse_decimal_or_none(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    if not match:
        return None
    try:
        return Decimal(match.group(0))
    except InvalidOperation:
        return None


def _build_credit_finance_records(start_date=None, end_date=None):
    credit_qs = Credit.objects.all().order_by("-date", "-id")
    cleared_qs = ClearedCredit.objects.select_related("credit").all().order_by("-date", "-id")

    if start_date:
        credit_qs = credit_qs.filter(date__gte=start_date)
        cleared_qs = cleared_qs.filter(date__gte=start_date)
    if end_date:
        credit_qs = credit_qs.filter(date__lte=end_date)
        cleared_qs = cleared_qs.filter(date__lte=end_date)

    records = []

    for c in credit_qs:
        orig = Decimal(str(c.original_amount or "0.00")).quantize(Decimal("0.01"))
        paid = Decimal(str(c.paid_amount or "0.00")).quantize(Decimal("0.01"))
        bal = max(Decimal("0.00"), (orig - paid).quantize(Decimal("0.01")))
        is_cleared = bal <= Decimal("0.00")

        records.append({
            "id": f"credit-{c.id}",
            "credit_id": c.id,
            "date": c.date.isoformat() if c.date else "",
            "customer_name": getattr(c, "customer_name", "") or "Customer",
            "phone_number": getattr(c, "phone_number", "") or "",
            "source": c.source or SOURCE_LABELS.get(c.source_type, c.source_type),
            "original_amount": str(orig),
            "paid_so_far": str(paid),
            "balance": str(bal),
            "status": "Paid" if is_cleared else "Outstanding",
        })

    for cl in cleared_qs:
        parent = cl.credit
        orig = Decimal(
            str(cl.original_amount or (parent.original_amount if parent else "0.00"))
        ).quantize(Decimal("0.01"))
        paid_this_tx = Decimal(str(cl.paid_amount or "0.00")).quantize(Decimal("0.01"))
        remain = Decimal(str(cl.remain_amount or "0.00")).quantize(Decimal("0.01"))
        total_paid = Decimal(str(parent.paid_amount if parent else paid_this_tx)).quantize(Decimal("0.01"))
        is_fully_paid = remain <= Decimal("0.00")

        records.append({
            "id": f"cleared-{cl.id}",
            "credit_id": parent.id if parent else None,
            "date": cl.date.isoformat() if cl.date else "",
            "customer_name": (
                getattr(cl, "customer_name", "")
                or (getattr(parent, "customer_name", "") if parent else "")
                or "Customer"
            ),
            "phone_number": (
                getattr(cl, "phone_number", "")
                or (getattr(parent, "phone_number", "") if parent else "")
                or ""
            ),
            "source": cl.sources or (parent.source if parent else "Credit"),
            "original_amount": str(orig),
            "paid_so_far": str(total_paid),
            "balance": str(remain),
            "status": "Paid" if is_fully_paid else "Partial",
        })

    records.sort(key=lambda r: r["date"], reverse=True)

    outstanding_credit = sum(
        (Decimal(r["balance"]) for r in records if r["status"] != "Paid"),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))

    paid_credit = sum(
        (Decimal(r["paid_so_far"]) for r in records if r["status"] == "Paid"),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))

    outstanding_count = sum(1 for r in records if r["status"] != "Paid")
    paid_count = sum(1 for r in records if r["status"] == "Paid")

    return {
        "outstanding_credit": str(outstanding_credit),
        "paid_credit": str(paid_credit),
        "outstanding_count": outstanding_count,
        "paid_count": paid_count,
        "count": len(records),
        "records": records,
    }


def send_credits_to_finance(start_date=None, end_date=None, finance_url=None):
    """Sends credit records from the credits app to the finance app via POST."""
    target_url = finance_url or getattr(
        settings,
        "FINANCE_CREDIT_SYNC_API_URL",
        "http://127.0.0.1:8000/finances/api/credit-items/",
    )
    payload = _build_credit_finance_records(start_date=start_date, end_date=end_date)
    body = json.dumps(payload).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    api_key = getattr(settings, "FINANCE_API_KEY", None) or getattr(settings, "CREDIT_API_KEY", None)
    if api_key:
        headers["X-API-Key"] = api_key

    req = Request(target_url, data=body, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {"status": resp.status}
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Finance API returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach Finance API at {target_url}: {exc.reason}") from exc


class SendCreditToFinanceAPIView(APIView):
    """POST/GET endpoint in credits app that sends credit data to the finance app."""

    def _handle_send(self, request):
        source_data = request.data if request.method == "POST" else request.query_params
        start_raw = str(source_data.get("start_date") or "").strip()
        end_raw = str(source_data.get("end_date") or "").strip()
        finance_url = str(source_data.get("finance_url") or "").strip() or None

        start_date = parse_date(start_raw) if start_raw else None
        end_date = parse_date(end_raw) if end_raw else None

        if start_raw and not start_date:
            return Response(
                {"sent": False, "error": "Invalid start_date. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if end_raw and not end_date:
            return Response(
                {"sent": False, "error": "Invalid end_date. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            finance_response = send_credits_to_finance(
                start_date=start_date,
                end_date=end_date,
                finance_url=finance_url,
            )
            return Response(
                {
                    "sent": True,
                    "count": finance_response.get("count", 0) if isinstance(finance_response, dict) else 0,
                    "finance_response": finance_response,
                },
                status=status.HTTP_200_OK,
            )
        except RuntimeError as exc:
            return Response(
                {"sent": False, "error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

    def post(self, request):
        return self._handle_send(request)

    def get(self, request):
        return self._handle_send(request)


class ReceiveCreditAPIView(APIView):
    def post(self, request):
        expected_key = getattr(settings, "CREDIT_API_KEY", None)
        if expected_key:
            provided_key = request.headers.get("X-API-Key")
            if provided_key != expected_key:
                return Response(
                    {"error": "Unauthorized: invalid or missing X-API-Key."},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

        data = request.data

        raw_status = str(data.get("status") or data.get("payment_status") or "credit").strip().lower()
        original_amount = parse_decimal_or_none(data.get("total_amount", data.get("original_amount")))

        if original_amount is None or original_amount <= Decimal("0.00"):
            return Response(
                {"error": "Valid positive total_amount is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if raw_status != "credit":
            return Response(
                {"saved": False, "message": "Transaction is not credit; not saved to Credit table."},
                status=status.HTTP_200_OK,
            )

        original_amount = original_amount.quantize(Decimal("0.01"))

        raw_type = str(data.get("source_type") or "").strip().lower()
        raw_source = str(data.get("source") or "").strip()

        if raw_type in ("local", "local milling", "customer milling") or raw_source.lower() in (
            "local milling",
            "customer milling",
        ):
            source_type = "local"
            source_label = raw_source or SOURCE_LABELS["local"]
        elif raw_type in ("school", "school milling", "school mill") or raw_source.lower() in (
            "school milling",
            "school mill",
        ):
            source_type = "school"
            source_label = raw_source or SOURCE_LABELS["school"]
        elif raw_type in ("bales", "bales sales", "unga sales") or raw_source.lower() in (
            "bales sales",
            "unga sales",
        ):
            source_type = "bales"
            source_label = raw_source or SOURCE_LABELS["bales"]
        else:
            return Response(
                {"error": "Invalid or missing source / source_type."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        customer_name = str(
            data.get("customer_name") or data.get("name") or data.get("customer") or ""
        ).strip()
        phone_number = str(
            data.get("phone_number") or data.get("phone") or data.get("customer_phone") or ""
        ).strip()

        kgs = parse_decimal_or_none(data.get("kgs"))
        if kgs is not None:
            kgs = kgs.quantize(Decimal("0.01"))

        unga_grade = data.get("unga_grade")
        if unga_grade is not None:
            unga_grade = str(unga_grade).strip() or None

        tx_date = parse_date(str(data.get("transaction_date") or data.get("date") or "")) or timezone.localdate()
        external_id = str(data.get("external_id") or "").strip() or None

        initial_paid = Decimal("0.00")
        initial_balance = original_amount
        initial_status = getattr(Credit.Status, "OPEN", "open")

        existing = Credit.objects.filter(external_id=external_id).first() if external_id else None

        if existing:
            existing.source = source_label
            existing.source_type = source_type
            existing.kgs = kgs
            existing.unga_grade = unga_grade
            existing.date = tx_date
            existing.original_amount = original_amount
            update_fields = [
                "source",
                "source_type",
                "kgs",
                "unga_grade",
                "date",
                "original_amount",
            ]
            if hasattr(existing, "customer_name"):
                existing.customer_name = customer_name
                update_fields.append("customer_name")
            if hasattr(existing, "phone_number"):
                existing.phone_number = phone_number
                update_fields.append("phone_number")
            existing.save(update_fields=update_fields)
            credit_obj = existing
            created = False
        else:
            create_kwargs = {
                "external_id": external_id,
                "source": source_label,
                "source_type": source_type,
                "kgs": kgs,
                "unga_grade": unga_grade,
                "date": tx_date,
                "original_amount": original_amount,
                "paid_amount": initial_paid,
                "balance": initial_balance,
                "status": initial_status,
            }
            if hasattr(Credit, "customer_name"):
                create_kwargs["customer_name"] = customer_name
            if hasattr(Credit, "phone_number"):
                create_kwargs["phone_number"] = phone_number

            credit_obj = Credit.objects.create(**create_kwargs)
            created = True

        payload = CreditSerializer(credit_obj).data
        payload["saved"] = True
        payload["created"] = created

        return Response(
            payload,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class CreditListAPIView(APIView):
    def get(self, request):
        queryset = Credit.objects.all().order_by("-date", "-id")

        source_type = (request.query_params.get("source_type") or "").strip().lower()
        if source_type:
            queryset = queryset.filter(source_type=source_type)

        credit_status = (request.query_params.get("status") or "").strip().lower()
        if credit_status:
            queryset = queryset.filter(status=credit_status)

        raw_date = (request.query_params.get("date") or "").strip()
        if raw_date:
            parsed_date = parse_date(raw_date)
            if parsed_date is None:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(date=parsed_date)

        serializer = CreditSerializer(queryset, many=True)

        return Response(
            {
                "count": len(serializer.data),
                "credits": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class ClearedCreditListAPIView(APIView):
    def get(self, request):
        queryset = ClearedCredit.objects.all().order_by("-date", "-id")
        serializer = ClearedCreditSerializer(queryset, many=True)
        return Response(
            {
                "count": len(serializer.data),
                "cleared_credits": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class ClearCreditAPIView(APIView):
    def post(self, request, pk):
        with transaction.atomic():
            credit_obj = get_object_or_404(Credit.objects.select_for_update(), pk=pk)

            current_original = Decimal(str(credit_obj.original_amount or "0.00")).quantize(Decimal("0.01"))
            current_paid = Decimal(str(credit_obj.paid_amount or "0.00")).quantize(Decimal("0.01"))
            current_balance = max(
                Decimal("0.00"), (current_original - current_paid).quantize(Decimal("0.01"))
            )

            if current_balance <= Decimal("0.00"):
                return Response(
                    {
                        "error": "This credit balance is already cleared.",
                        "remain_amount": "0.00",
                        "balance": "0.00",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            mode = str(request.data.get("mode") or "").strip().upper()
            raw_amount = request.data.get("amount")

            if mode == "FULL" and (raw_amount is None or raw_amount == ""):
                pay_amount = current_balance
            else:
                pay_amount = parse_decimal_or_none(raw_amount)

            if pay_amount is None or pay_amount <= Decimal("0.00"):
                return Response(
                    {"error": "Enter a valid positive payment amount."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            pay_amount = pay_amount.quantize(Decimal("0.01"))
            if pay_amount > current_balance:
                return Response(
                    {
                        "error": f"Payment amount cannot exceed balance due ({current_balance}).",
                        "remain_amount": str(current_balance),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payment_date = parse_date(str(request.data.get("payment_date") or "")) or timezone.localdate()
            remain_amount = max(
                Decimal("0.00"), (current_balance - pay_amount).quantize(Decimal("0.01"))
            )
            is_partial = remain_amount > Decimal("0.00")

            customer_name = str(
                getattr(credit_obj, "customer_name", "")
                or request.data.get("customer_name")
                or ""
            ).strip()
            phone_number = str(
                getattr(credit_obj, "phone_number", "")
                or request.data.get("phone_number")
                or ""
            ).strip()

            if hasattr(credit_obj, "customer_name") and customer_name and not credit_obj.customer_name:
                credit_obj.customer_name = customer_name
            if hasattr(credit_obj, "phone_number") and phone_number and not credit_obj.phone_number:
                credit_obj.phone_number = phone_number

            credit_obj.paid_amount = (current_paid + pay_amount).quantize(Decimal("0.01"))
            credit_obj.save()

            cleared_kwargs = {
                "credit": credit_obj,
                "sources": credit_obj.source,
                "original_amount": current_original,
                "paid_amount": pay_amount,
                "remain_amount": remain_amount,
                "date": payment_date,
            }
            if hasattr(ClearedCredit, "customer_name"):
                cleared_kwargs["customer_name"] = customer_name
            if hasattr(ClearedCredit, "phone_number"):
                cleared_kwargs["phone_number"] = phone_number

            cleared_entry = ClearedCredit.objects.create(**cleared_kwargs)

        payload = CreditSerializer(credit_obj).data
        payload["cleared_record_id"] = cleared_entry.id
        payload["cleared_amount"] = str(pay_amount)
        payload["remain_amount"] = str(remain_amount)
        payload["remaining_amount"] = str(remain_amount)
        payload["is_partial"] = is_partial
        payload["clearance_type"] = "partial" if is_partial else "full"
        payload["customer_name"] = customer_name
        payload["phone_number"] = phone_number
        payload["cleared_record"] = ClearedCreditSerializer(cleared_entry).data
        return Response(payload, status=status.HTTP_200_OK)


class CreditPayAPIView(APIView):
    def post(self, request, pk):
        return ClearCreditAPIView().post(request, pk)