import re
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import api_view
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