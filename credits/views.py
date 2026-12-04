import re
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Credit
from .serializers import CreditSerializer


def credits_view(request):
    return render(request, 'credits/credits.html')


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
        initial_status = getattr(Credit.Status, "CREDIT", "credit")

        existing = Credit.objects.filter(external_id=external_id).first() if external_id else None

        if existing:
            existing.source = source_label
            existing.source_type = source_type
            existing.kgs = kgs
            existing.unga_grade = unga_grade
            existing.date = tx_date
            existing.original_amount = original_amount
            existing.save(
                update_fields=[
                    "source",
                    "source_type",
                    "kgs",
                    "unga_grade",
                    "date",
                    "original_amount",
                ]
            )
            credit_obj = existing
            created = False
        else:
            credit_obj = Credit.objects.create(
                external_id=external_id,
                source=source_label,
                source_type=source_type,
                kgs=kgs,
                unga_grade=unga_grade,
                date=tx_date,
                original_amount=original_amount,
                paid_amount=initial_paid,
                balance=initial_balance,
                status=initial_status,
            )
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