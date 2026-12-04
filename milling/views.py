import logging
import re
from decimal import Decimal
import requests
from django.conf import settings
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import LocalMilling, SchoolMillRecords
from .serializers import LocalMIllingSerializer, SchoolMillRecordsSerializer

logger = logging.getLogger(__name__)

GRADE_RATES = {
    "Grade 1": Decimal("8.00"),
    "Grade 2": Decimal("10.00"),
}
SCHOOL_BAG_PRICE = Decimal("5720.00")


def extract_kgs(value):
    if not value:
        return Decimal("0.00")
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    return Decimal(match.group(0)) if match else Decimal("0.00")


def normalize_payment_status(value):
    if not value:
        return "Paid"
    cleaned = str(value).strip().lower()
    return "Credit" if cleaned == "credit" else "Paid"


def _resolve_payment_status(serializer, request_data):
    raw_status = serializer.validated_data.get("payment_status")
    if not raw_status and isinstance(request_data, dict):
        raw_status = request_data.get("payment_status") or request_data.get("status")
    return normalize_payment_status(raw_status)


def _extract_customer_name(request_data, fallback=""):
    if isinstance(request_data, dict):
        for key in ("customer_name", "name", "customer"):
            val = request_data.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    return str(fallback or "").strip()


def _extract_phone_number(request_data, fallback=""):
    if isinstance(request_data, dict):
        for key in ("phone_number", "phone", "customer_phone"):
            val = request_data.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    return str(fallback or "").strip()


# Helper function to send the credit data to the Credit App
def send_credit_to_credit_app(*, external_id, source, source_type, total_amount, transaction_date, extra=None):
    credit_url = getattr(settings, "CREDIT_APP_INGEST_URL", None)
    if not credit_url:
        logger.error("CREDIT_APP_INGEST_URL is not configured in settings.")
        return False, "CREDIT_APP_INGEST_URL is not configured."

    payload = {
        "external_id": external_id,
        "source": source,            # "Local Milling" or "School Milling"
        "source_type": source_type,  # "local" or "school"
        "total_amount": str(total_amount),
        "amount_paid": "0.00",
        "status": "Credit",
        "transaction_date": str(transaction_date),
    }
    if extra:
        payload.update(extra)

    headers = {"Content-Type": "application/json"}
    api_key = getattr(settings, "CREDIT_API_KEY", None)
    if api_key:
        headers["X-API-Key"] = api_key

    try:
        response = requests.post(credit_url, json=payload, headers=headers, timeout=5)
        response.raise_for_status()
        return True, response.json() if response.content else {"status": "sent"}
    except requests.RequestException as exc:
        logger.error(
            "Failed to send credit record %s to %s: %s",
            external_id,
            credit_url,
            exc,
        )
        return False, str(exc)


# API endpoint that checks payment_status == "Credit" and sends to the Credit App
class CheckAndSendCreditAPIView(APIView):
    def post(self, request):
        raw_source = str(request.data.get("source_type") or request.data.get("source") or "").strip().lower()
        if raw_source in ("local", "local milling", "customer milling"):
            source_type = "local"
            source_label = "Local Milling"
            model_cls = LocalMilling
        elif raw_source in ("school", "school milling", "school mill"):
            source_type = "school"
            source_label = "School Milling"
            model_cls = SchoolMillRecords
        else:
            return Response(
                {"error": "Invalid source_type. Use 'local' or 'school'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_id = request.data.get("record_id") or request.data.get("id")
        if record_id is not None:
            try:
                record = model_cls.objects.get(pk=int(record_id))
            except (ValueError, TypeError, model_cls.DoesNotExist):
                return Response(
                    {"error": f"{source_label} record with id={record_id} not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            payment_status = normalize_payment_status(getattr(record, "payment_status", "Paid"))
            if payment_status != "Credit":
                return Response(
                    {
                        "sent": False,
                        "payment_status": payment_status,
                        "message": "Payment status is not Credit.",
                    },
                    status=status.HTTP_200_OK,
                )

            tx_date = getattr(record, "date_milled", None) or timezone.localdate()
            if source_type == "local":
                total_amount = Decimal(str(record.total_cost or "0.00")).quantize(Decimal("0.01"))
                customer_name = _extract_customer_name(request.data, getattr(record, "customer_name", ""))
                phone_number = _extract_phone_number(request.data, getattr(record, "phone_number", ""))
                extra = {
                    "unga_grade": record.unga_grade,
                    "kgs": str(record.kgs),
                    "customer_name": customer_name,
                    "phone_number": phone_number,
                }
            else:
                total_amount = Decimal(str(record.total_value or "0.00")).quantize(Decimal("0.01"))
                customer_name = _extract_customer_name(request.data, getattr(record, "customer_name", "") or record.name_of_school)
                phone_number = _extract_phone_number(request.data, getattr(record, "phone_number", ""))
                extra = {
                    "name_of_school": record.name_of_school,
                    "number_of_bags": record.number_of_bags,
                    "customer_name": customer_name,
                    "phone_number": phone_number,
                }
            external_id = f"{source_type}-milling-{record.id}"
        else:
            payment_status = normalize_payment_status(
                request.data.get("payment_status") or request.data.get("status")
            )
            if payment_status != "Credit":
                return Response(
                    {
                        "sent": False,
                        "payment_status": payment_status,
                        "message": "Payment status is not Credit.",
                    },
                    status=status.HTTP_200_OK,
                )

            try:
                total_amount = Decimal(str(request.data.get("total_amount", "0.00"))).quantize(Decimal("0.01"))
            except Exception:
                return Response({"error": "Invalid total_amount."}, status=status.HTTP_400_BAD_REQUEST)

            if total_amount <= Decimal("0.00"):
                return Response({"error": "total_amount must be greater than 0."}, status=status.HTTP_400_BAD_REQUEST)

            tx_date = parse_date(str(request.data.get("transaction_date") or "")) or timezone.localdate()
            external_id = str(request.data.get("external_id") or f"{source_type}-milling-{timezone.now().timestamp()}")
            customer_name = _extract_customer_name(request.data, request.data.get("name_of_school", ""))
            phone_number = _extract_phone_number(request.data)
            extra = {
                k: v
                for k, v in request.data.items()
                if k not in {"source", "source_type", "payment_status", "status", "total_amount", "transaction_date", "external_id"}
            }
            if customer_name and "customer_name" not in extra:
                extra["customer_name"] = customer_name
            if phone_number and "phone_number" not in extra:
                extra["phone_number"] = phone_number

        ok, detail = send_credit_to_credit_app(
            external_id=external_id,
            source=source_label,
            source_type=source_type,
            total_amount=total_amount,
            transaction_date=tx_date,
            extra=extra,
        )
        if not ok:
            return Response(
                {"sent": False, "source_type": source_type, "error": detail},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                "sent": True,
                "external_id": external_id,
                "source": source_label,
                "source_type": source_type,
                "payment_status": "Credit",
                "total_amount": str(total_amount),
                "customer_name": extra.get("customer_name", ""),
                "phone_number": extra.get("phone_number", ""),
                "credit_app_response": detail,
            },
            status=status.HTTP_200_OK,
        )


def milling_view(request):
    return render(request, "milling/milling.html")


class LocalMillingAPIView(generics.ListCreateAPIView):
    queryset = LocalMilling.objects.all()
    serializer_class = LocalMIllingSerializer

    def perform_create(self, serializer):
        kgs_raw = serializer.validated_data.get("kgs")
        grade = serializer.validated_data.get("unga_grade")
        payment_status = _resolve_payment_status(serializer, self.request.data)
        customer_name = _extract_customer_name(
            self.request.data, serializer.validated_data.get("customer_name", "")
        )
        phone_number = _extract_phone_number(
            self.request.data, serializer.validated_data.get("phone_number", "")
        )

        kg_amount = extract_kgs(kgs_raw)
        if kg_amount <= Decimal("0.00"):
            raise ValidationError({"kgs": "Enter a valid positive weight in kgs."})

        rate = GRADE_RATES.get(grade)
        if rate is None:
            raise ValidationError({"unga_grade": "Invalid grade. Choose 'Grade 1' or 'Grade 2'."})

        if payment_status == "Credit":
            if not customer_name:
                raise ValidationError({"customer_name": ["Customer name is required for Credit records."]})
            if not phone_number:
                raise ValidationError({"phone_number": ["Phone number is required for Credit records."]})

        calculated_cost = (kg_amount * rate).quantize(Decimal("0.01"))
        save_kwargs = {"total_cost": calculated_cost}
        if hasattr(LocalMilling, "payment_status"):
            save_kwargs["payment_status"] = payment_status
        if hasattr(LocalMilling, "customer_name"):
            save_kwargs["customer_name"] = customer_name
        if hasattr(LocalMilling, "phone_number"):
            save_kwargs["phone_number"] = phone_number

        instance = serializer.save(**save_kwargs)

        if payment_status == "Credit":
            tx_date = getattr(instance, "date_milled", None) or timezone.localdate()
            ok, detail = send_credit_to_credit_app(
                external_id=f"local-milling-{instance.id}",
                source="Local Milling",
                source_type="local",
                total_amount=instance.total_cost,
                transaction_date=tx_date,
                extra={
                    "unga_grade": instance.unga_grade,
                    "kgs": str(instance.kgs),
                    "customer_name": getattr(instance, "customer_name", customer_name),
                    "phone_number": getattr(instance, "phone_number", phone_number),
                },
            )
            if not ok:
                logger.warning("Local milling credit sync failed for id=%s: %s", instance.id, detail)


class SchoolMillRecordsAPIView(generics.ListCreateAPIView):
    queryset = SchoolMillRecords.objects.all()
    serializer_class = SchoolMillRecordsSerializer

    def perform_create(self, serializer):
        bags = serializer.validated_data.get("number_of_bags")
        payment_status = _resolve_payment_status(serializer, self.request.data)
        school_name = str(
            serializer.validated_data.get("name_of_school")
            or self.request.data.get("name_of_school")
            or ""
        ).strip()
        customer_name = _extract_customer_name(
            self.request.data, serializer.validated_data.get("customer_name", "") or school_name
        )
        phone_number = _extract_phone_number(
            self.request.data, serializer.validated_data.get("phone_number", "")
        )

        if bags is None or int(bags) <= 0:
            raise ValidationError({"number_of_bags": "Number of bags must be greater than 0."})

        if payment_status == "Credit" and not phone_number:
            raise ValidationError({"phone_number": ["Phone number is required for Credit records."]})

        calculated_value = (Decimal(int(bags)) * SCHOOL_BAG_PRICE).quantize(Decimal("0.01"))
        save_kwargs = {"total_value": calculated_value}
        if hasattr(SchoolMillRecords, "payment_status"):
            save_kwargs["payment_status"] = payment_status
        if hasattr(SchoolMillRecords, "customer_name"):
            save_kwargs["customer_name"] = customer_name
        if hasattr(SchoolMillRecords, "phone_number"):
            save_kwargs["phone_number"] = phone_number

        instance = serializer.save(**save_kwargs)

        if payment_status == "Credit":
            tx_date = getattr(instance, "date_milled", None) or timezone.localdate()
            resolved_name = getattr(instance, "customer_name", "") or customer_name or instance.name_of_school
            resolved_phone = getattr(instance, "phone_number", "") or phone_number
            ok, detail = send_credit_to_credit_app(
                external_id=f"school-milling-{instance.id}",
                source="School Milling",
                source_type="school",
                total_amount=instance.total_value,
                transaction_date=tx_date,
                extra={
                    "name_of_school": instance.name_of_school,
                    "number_of_bags": instance.number_of_bags,
                    "customer_name": resolved_name,
                    "phone_number": resolved_phone,
                },
            )
            if not ok:
                logger.warning("School milling credit sync failed for id=%s: %s", instance.id, detail)


class DailyMillingSummaryAPIView(APIView):
    def get(self, request):
        raw_date = request.query_params.get("date")
        selected_date = parse_date(raw_date) if raw_date else timezone.localdate()

        if raw_date and selected_date is None:
            return Response(
                {"error": "Invalid date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        local_qs = LocalMilling.objects.filter(date_milled=selected_date).order_by("-id")
        school_qs = SchoolMillRecords.objects.filter(date_milled=selected_date).order_by("-id")

        local_records = []
        total_kgs = Decimal("0.00")
        paid_money = Decimal("0.00")
        credit_money = Decimal("0.00")

        for row in local_qs:
            extracted = extract_kgs(row.kgs)
            total_kgs += extracted
            status_val = normalize_payment_status(getattr(row, "payment_status", "Paid"))
            amount_dec = Decimal(row.total_cost or "0.00")

            if status_val == "Credit":
                credit_money += amount_dec
            else:
                paid_money += amount_dec

            local_records.append(
                {
                    "id": row.id,
                    "source": "Local Milling",
                    "customer_name": getattr(row, "customer_name", ""),
                    "phone_number": getattr(row, "phone_number", ""),
                    "kgs": row.kgs,
                    "kgs_value": str(extracted),
                    "unga_grade": row.unga_grade,
                    "amount": str(row.total_cost),
                    "payment_status": status_val,
                    "date_milled": str(row.date_milled),
                }
            )

        school_records = []
        for row in school_qs:
            status_val = normalize_payment_status(getattr(row, "payment_status", "Paid"))
            amount_dec = Decimal(row.total_value or "0.00")

            if status_val == "Credit":
                credit_money += amount_dec
            else:
                paid_money += amount_dec

            school_records.append(
                {
                    "id": row.id,
                    "source": "School Mill",
                    "name_of_school": row.name_of_school,
                    "customer_name": getattr(row, "customer_name", "") or row.name_of_school,
                    "phone_number": getattr(row, "phone_number", ""),
                    "number_of_bags": row.number_of_bags,
                    "amount": str(row.total_value),
                    "payment_status": status_val,
                    "date_milled": str(row.date_milled),
                }
            )

        local_money = local_qs.aggregate(total=Sum("total_cost"))["total"] or Decimal("0.00")
        school_money = school_qs.aggregate(total=Sum("total_value"))["total"] or Decimal("0.00")
        total_money_collected = local_money + school_money

        return Response(
            {
                "date": str(selected_date),
                "summary": {
                    "total_kgs": str(total_kgs),
                    "local_money_collected": str(local_money),
                    "school_money_collected": str(school_money),
                    "total_money_collected": str(total_money_collected),
                    "paid_money_collected": str(paid_money.quantize(Decimal("0.01"))),
                    "credit_money_collected": str(credit_money.quantize(Decimal("0.01"))),
                },
                "local_records": local_records,
                "school_records": school_records,
            },
            status=status.HTTP_200_OK,
        )