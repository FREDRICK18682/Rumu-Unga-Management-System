import logging
from decimal import Decimal

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from inventory.models import UngaBale
from inventory.services import get_available_bales, reduce_stock
from .models import PaidBalesRecords, RecordsOfUnpaidBales
from .serializers import (
    PaidBalesRecordsSerializer,
    RecordsOfUnpaidBalesSerializer,
)

logger = logging.getLogger(__name__)

BALE_PRICE = Decimal("1500.00")
VALID_BALE_SIZES = ("1KG", "2KG")
LATEST_INVENTORY_BALE_STOCK_KEY = "latest_inventory_bale_stock"
SALES_FINANCE_SYNC_KEY = "sales_finance_sync_status"


def sale_home(request):
    return render(request, "sales/sales.html")


def _parse_bool(val, default=True):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _get_db_bales_total():
    total = UngaBale.objects.aggregate(total=Sum("number_of_bales"))["total"]
    return int(total or 0)


def _validate_and_reduce_stock(bales_needed):
    if bales_needed <= 0:
        raise ValidationError({"number_of_bales": "Number of bales must be greater than 0."})

    available = get_available_bales()
    if available <= 0:
        raise ValidationError({"number_of_bales": "No bales left in store."})
    if bales_needed > available:
        raise ValidationError(
            {"number_of_bales": f"Only {available} bales available in store."}
        )
    if not reduce_stock(bales_needed):
        raise ValidationError({"number_of_bales": "Could not reduce bale stock. Try again."})


def _calculate_bale_total(bales_needed):
    return (Decimal(bales_needed) * BALE_PRICE).quantize(Decimal("0.01"))


def _extract_bale_size(data):
    raw_size = (
        data.get("bale_size")
        or data.get("unga_bale_size")
        or data.get("bale_type")
        or ""
    )
    normalized = str(raw_size).strip().upper().replace(" ", "")
    if "1KG" in normalized or normalized in ("1KGS", "1"):
        return "1KG"
    if "2KG" in normalized or normalized in ("2KGS", "2"):
        return "2KG"
    raise ValidationError(
        {"bale_size": "Select a valid unga bale size ('1KG' or '2KG')."}
    )


def _get_bale_size_field():
    field_names = {f.name for f in UngaBale._meta.fields}
    for candidate in ("packets_kg", "bale_type", "bale_size"):
        if candidate in field_names:
            return candidate
    return None


def _matches_bale_size(bale, size_field, target_size):
    if not size_field:
        return True
    raw_val = getattr(bale, size_field, "")
    tokens = [
        part.strip().upper()
        for part in str(raw_val or "").replace(",", " ").replace("/", " ").split()
        if part.strip()
    ]
    if target_size == "1KG":
        return "1KG" in tokens or "1KGS" in tokens or "1" in tokens
    if target_size == "2KG":
        return "2KG" in tokens or "2KGS" in tokens or "2" in tokens
    return False


def _reduce_sized_bales_in_db(bales_needed, bale_size):
    """Lock matching UngaBale rows, check availability for bale_size, and deduct bales_needed."""
    if bales_needed <= 0:
        raise ValidationError({"number_of_bales": "Number of bales must be greater than 0."})

    size_field = _get_bale_size_field()
    matching_bales = [
        b for b in UngaBale.objects.select_for_update().order_by("id")
        if _matches_bale_size(b, size_field, bale_size)
    ]

    available_for_size = sum(int(b.number_of_bales or 0) for b in matching_bales)
    if available_for_size <= 0:
        raise ValidationError(
            {"number_of_bales": f"No {bale_size} bales left in store."}
        )
    if available_for_size < bales_needed:
        raise ValidationError(
            {
                "number_of_bales": (
                    f"Only {available_for_size} {bale_size} bales available in store "
                    f"(requested {bales_needed})."
                )
            }
        )

    remaining_to_deduct = bales_needed
    for bale in matching_bales:
        if remaining_to_deduct <= 0:
            break
        current_count = int(bale.number_of_bales or 0)
        if current_count <= 0:
            continue
        deduct = min(current_count, remaining_to_deduct)
        bale.number_of_bales = current_count - deduct
        bale.save(update_fields=["number_of_bales"])
        remaining_to_deduct -= deduct

    return sum(int(b.number_of_bales or 0) for b in matching_bales)


def _post_bales_credit(*, external_id, total_amount, transaction_date, extra=None):
    credit_url = getattr(settings, "CREDIT_APP_INGEST_URL", None)
    if not credit_url:
        return False, "CREDIT_APP_INGEST_URL is not configured."

    payload = {
        "external_id": external_id,
        "source": "Bales Sales",
        "source_type": "bales",
        "total_amount": str(Decimal(str(total_amount)).quantize(Decimal("0.01"))),
        "amount_paid": "0.00",
        "status": "Credit",
        "payment_status": "Credit",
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
        logger.error("Failed to send unpaid bales record %s to credit app: %s", external_id, exc)
        return False, str(exc)


def _resolve_record_bale_size(record, fallback="1KG"):
    for attr in ("bale_size", "unga_bale_size", "bale_type"):
        val = getattr(record, attr, None)
        if val is not None and str(val).strip() != "":
            normalized = str(val).strip().upper().replace(" ", "")
            if "2KG" in normalized or normalized in ("2KGS", "2"):
                return "2KG"
            if "1KG" in normalized or normalized in ("1KGS", "1"):
                return "1KG"
            return str(val).strip()
    return fallback


def _build_sales_finance_payload(*, start_date=None, end_date=None, include_unpaid=True):
    paid_qs = PaidBalesRecords.objects.all().order_by("-date_bought", "-id")
    unpaid_qs = RecordsOfUnpaidBales.objects.all().order_by("-date_bought", "-id")

    if start_date:
        paid_qs = paid_qs.filter(date_bought__gte=start_date)
        unpaid_qs = unpaid_qs.filter(date_bought__gte=start_date)
    if end_date:
        paid_qs = paid_qs.filter(date_bought__lte=end_date)
        unpaid_qs = unpaid_qs.filter(date_bought__lte=end_date)

    records = []
    bales_1kg_sold = 0
    bales_2kg_sold = 0
    money_1kg_collected = Decimal("0.00")
    money_2kg_collected = Decimal("0.00")
    total_money_collected = Decimal("0.00")

    for rec in paid_qs:
        bales_count = int(getattr(rec, "number_of_bales", 0) or 0)
        amount = Decimal(str(getattr(rec, "money_collected", None) or "0.00")).quantize(
            Decimal("0.01")
        )
        if amount <= Decimal("0.00") and bales_count > 0:
            amount = _calculate_bale_total(bales_count)

        bale_size = _resolve_record_bale_size(rec, fallback="1KG")
        if bale_size == "2KG":
            bales_2kg_sold += bales_count
            money_2kg_collected += amount
        else:
            bales_1kg_sold += bales_count
            money_1kg_collected += amount

        total_money_collected += amount
        tx_date = getattr(rec, "date_bought", None) or timezone.localdate()

        records.append(
            {
                "external_id": f"paid-bales-{rec.id}",
                "source_model": "PaidBalesRecords",
                "source_id": rec.id,
                "date": str(tx_date),
                "bale_size": bale_size,
                "bale_type": f"{bale_size} Bales",
                "number_of_bales": bales_count,
                "bales_sold": bales_count,
                "status": "Paid",
                "amount": str(amount),
            }
        )

    if include_unpaid:
        for rec in unpaid_qs:
            bales_count = int(getattr(rec, "number_of_bales", 0) or 0)
            amount = Decimal(str(getattr(rec, "total_value", None) or "0.00")).quantize(
                Decimal("0.01")
            )
            if amount <= Decimal("0.00") and bales_count > 0:
                amount = _calculate_bale_total(bales_count)

            bale_size = _resolve_record_bale_size(rec, fallback="1KG")
            tx_date = getattr(rec, "date_bought", None) or timezone.localdate()

            records.append(
                {
                    "external_id": f"unpaid-bales-{rec.id}",
                    "source_model": "RecordsOfUnpaidBales",
                    "source_id": rec.id,
                    "date": str(tx_date),
                    "bale_size": bale_size,
                    "bale_type": f"{bale_size} Bales",
                    "number_of_bales": bales_count,
                    "bales_sold": bales_count,
                    "customer_name": getattr(rec, "customer_name", "") or "",
                    "phone_number": getattr(rec, "phone_number", "") or "",
                    "status": "Unpaid",
                    "amount": str(amount),
                }
            )

    return {
        "department": "sales",
        "start_date": str(start_date) if start_date else None,
        "end_date": str(end_date) if end_date else None,
        "summary": {
            "bales_1kg_sold": bales_1kg_sold,
            "money_1kg_collected": str(money_1kg_collected.quantize(Decimal("0.01"))),
            "bales_2kg_sold": bales_2kg_sold,
            "money_2kg_collected": str(money_2kg_collected.quantize(Decimal("0.01"))),
            "total_bales_sold": bales_1kg_sold + bales_2kg_sold,
            "total_money_collected": str(total_money_collected.quantize(Decimal("0.01"))),
        },
        "records": records,
    }


# API to send the UNpaid Bales data to the credit app
class SendUnpaidBalesCreditAPIView(APIView):
    def post(self, request):
        record_id = request.data.get("record_id") or request.data.get("id")

        if record_id is not None:
            try:
                record = RecordsOfUnpaidBales.objects.get(pk=int(record_id))
            except (ValueError, TypeError, RecordsOfUnpaidBales.DoesNotExist):
                return Response(
                    {"error": f"Unpaid bales record with id={record_id} not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            bales_count = int(getattr(record, "number_of_bales", 0) or 0)
            total_amount = Decimal(str(record.total_value or "0.00")).quantize(Decimal("0.01"))
            if total_amount <= Decimal("0.00") and bales_count > 0:
                total_amount = _calculate_bale_total(bales_count)

            tx_date = getattr(record, "date_bought", None) or timezone.localdate()
            external_id = f"bales-sales-{record.id}"
            extra = {
                "number_of_bales": bales_count,
                "customer_name": getattr(record, "customer_name", "") or "",
                "phone_number": getattr(record, "phone_number", "") or "",
            }
            bale_size = getattr(record, "bale_size", None) or request.data.get("bale_size")
            if bale_size:
                extra["bale_size"] = bale_size
        else:
            bales_raw = request.data.get("number_of_bales")
            total_raw = request.data.get("total_amount") or request.data.get("total_value")

            if total_raw is not None and str(total_raw).strip() != "":
                try:
                    total_amount = Decimal(str(total_raw)).quantize(Decimal("0.01"))
                except Exception:
                    return Response(
                        {"error": "Invalid total_amount."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                try:
                    bales_int = int(bales_raw)
                except (TypeError, ValueError):
                    return Response(
                        {"error": "Provide record_id, number_of_bales, or total_amount."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if bales_int <= 0:
                    return Response(
                        {"error": "number_of_bales must be greater than 0."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                total_amount = _calculate_bale_total(bales_int)

            if total_amount <= Decimal("0.00"):
                return Response(
                    {"error": "total_amount must be greater than 0."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            tx_date = (
                parse_date(str(request.data.get("transaction_date") or request.data.get("date_bought") or ""))
                or timezone.localdate()
            )
            external_id = str(
                request.data.get("external_id") or f"bales-sales-{timezone.now().timestamp()}"
            )
            extra = {
                k: v
                for k, v in request.data.items()
                if k not in {"external_id", "total_amount", "total_value", "transaction_date", "date_bought"}
            }

        ok, detail = _post_bales_credit(
            external_id=external_id,
            total_amount=total_amount,
            transaction_date=tx_date,
            extra=extra,
        )
        if not ok:
            return Response(
                {"sent": False, "source_type": "bales", "error": detail},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                "sent": True,
                "external_id": external_id,
                "source": "Bales Sales",
                "source_type": "bales",
                "status": "Credit",
                "total_amount": str(total_amount),
                "customer_name": extra.get("customer_name", ""),
                "phone_number": extra.get("phone_number", ""),
                "credit_app_response": detail,
            },
            status=status.HTTP_200_OK,
        )


class PaidBalesRecordsAPIView(generics.ListCreateAPIView):
    queryset = PaidBalesRecords.objects.all()
    serializer_class = PaidBalesRecordsSerializer

    def perform_create(self, serializer):
        bales_needed = int(serializer.validated_data.get("number_of_bales", 0))
        calculated_money = _calculate_bale_total(bales_needed)
        with transaction.atomic():
            if any(k in self.request.data for k in ("bale_size", "unga_bale_size", "bale_type")):
                bale_size = _extract_bale_size(self.request.data)
                _reduce_sized_bales_in_db(bales_needed, bale_size)
            else:
                _validate_and_reduce_stock(bales_needed)
            serializer.save(money_collected=calculated_money)


class RecordsOfUnpaidBalesAPIView(generics.ListCreateAPIView):
    queryset = RecordsOfUnpaidBales.objects.all()
    serializer_class = RecordsOfUnpaidBalesSerializer

    def perform_create(self, serializer):
        customer_name = str(self.request.data.get("customer_name") or "").strip()
        phone_number = str(self.request.data.get("phone_number") or "").strip()
        if not customer_name:
            raise ValidationError({"customer_name": ["Customer name is required."]})
        if not phone_number:
            raise ValidationError({"phone_number": ["Phone number is required."]})

        bales_needed = int(serializer.validated_data.get("number_of_bales", 0))
        calculated_value = _calculate_bale_total(bales_needed)
        with transaction.atomic():
            if any(k in self.request.data for k in ("bale_size", "unga_bale_size", "bale_type")):
                bale_size = _extract_bale_size(self.request.data)
                _reduce_sized_bales_in_db(bales_needed, bale_size)
            else:
                _validate_and_reduce_stock(bales_needed)
            instance = serializer.save(
                customer_name=customer_name,
                phone_number=phone_number,
                total_value=calculated_value,
            )

        tx_date = getattr(instance, "date_bought", None) or timezone.localdate()
        extra = {
            "number_of_bales": instance.number_of_bales,
            "customer_name": instance.customer_name,
            "phone_number": instance.phone_number,
        }
        bale_size = getattr(instance, "bale_size", None) or self.request.data.get("bale_size")
        if bale_size:
            extra["bale_size"] = bale_size

        _post_bales_credit(
            external_id=f"bales-sales-{instance.id}",
            total_amount=instance.total_value,
            transaction_date=tx_date,
            extra=extra,
        )


class DailySalesSummeryAPiView(APIView):
    def get(self, request):
        raw_date = request.query_params.get("date")
        if raw_date:
            parsed = parse_date(raw_date)
            if parsed is None:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            selected_date = parsed
        else:
            selected_date = timezone.localdate()

        paid_summary = PaidBalesRecords.objects.filter(date_bought=selected_date).aggregate(
            total_bales=Sum("number_of_bales"),
            total_money=Sum("money_collected"),
        )

        unpaid_summary = RecordsOfUnpaidBales.objects.filter(date_bought=selected_date).aggregate(
            total_bales=Sum("number_of_bales"),
            total_cost=Sum("total_value"),
        )

        paid_bales = paid_summary["total_bales"] or 0
        paid_money = paid_summary["total_money"] or Decimal("0.00")

        unpaid_bales = unpaid_summary["total_bales"] or 0
        unpaid_cost = unpaid_summary["total_cost"] or Decimal("0.00")

        raw_data = {
            "date": str(selected_date),
            "paid_sales": {
                "bales_sold": paid_bales,
                "money_collected": str(paid_money),
            },
            "unpaid_sales": {
                "bales_unpaid": unpaid_bales,
                "total_value": str(unpaid_cost),
            },
        }

        return Response(raw_data, status=status.HTTP_200_OK)


class ReceiveBaleStockAPIView(APIView):
    def post(self, request):
        try:
            bales_1kg = int(request.data.get("bales_1kg", 0))
            bales_2kg = int(request.data.get("bales_2kg", 0))
            bales_stock = int(
                request.data.get("bales_stock", bales_1kg + bales_2kg)
            )
        except (TypeError, ValueError):
            return Response(
                {"error": "bales_1kg, bales_2kg, and bales_stock must be whole numbers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if bales_1kg < 0 or bales_2kg < 0 or bales_stock < 0:
            return Response(
                {"error": "Bale counts cannot be negative."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        expected_key = getattr(settings, "SALES_API_KEY", None)
        if expected_key:
            provided_key = request.headers.get("X-API-Key")
            if provided_key != expected_key:
                return Response(
                    {"error": "Unauthorized API key."},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

        stock_snapshot = {
            "bales_1kg": bales_1kg,
            "bales_2kg": bales_2kg,
            "bales_stock": bales_stock,
            "updated_at": timezone.now().isoformat(),
        }
        cache.set(LATEST_INVENTORY_BALE_STOCK_KEY, stock_snapshot, timeout=None)

        return Response(
            {
                "received": True,
                "source": "inventory",
                "stock": stock_snapshot,
            },
            status=status.HTTP_200_OK,
        )

    def get(self, request):
        stock_snapshot = cache.get(LATEST_INVENTORY_BALE_STOCK_KEY) or {
            "bales_1kg": 0,
            "bales_2kg": 0,
            "bales_stock": 0,
            "updated_at": None,
        }
        return Response(
            {
                "source": "inventory",
                "stock": stock_snapshot,
            },
            status=status.HTTP_200_OK,
        )


class ProcessBaleSalePaymentAPIView(APIView):
    def post(self, request):
        raw_bales = request.data.get("number_of_bales")
        try:
            bales_to_sell = int(raw_bales)
        except (TypeError, ValueError):
            return Response(
                {"number_of_bales": ["Enter a valid whole number of bales."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if bales_to_sell <= 0:
            return Response(
                {"number_of_bales": ["Number of bales must be greater than 0."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        bale_size = None
        if any(k in request.data for k in ("bale_size", "unga_bale_size", "bale_type")):
            try:
                bale_size = _extract_bale_size(request.data)
            except ValidationError as exc:
                return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        amount_due = _calculate_bale_total(bales_to_sell)

        paid_record_data = {
            "number_of_bales": bales_to_sell,
            "money_collected": amount_due,
        }
        if "date_bought" in request.data and request.data["date_bought"]:
            paid_record_data["date_bought"] = request.data["date_bought"]
        if bale_size and hasattr(PaidBalesRecords, "bale_size"):
            paid_record_data["bale_size"] = bale_size

        try:
            with transaction.atomic():
                if bale_size:
                    _reduce_sized_bales_in_db(bales_to_sell, bale_size)
                else:
                    _validate_and_reduce_stock(bales_to_sell)
                serializer = PaidBalesRecordsSerializer(data=paid_record_data)
                serializer.is_valid(raise_exception=True)
                record = serializer.save(money_collected=amount_due)
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        remaining = get_available_bales()

        return Response(
            {
                "paid": True,
                "message": "Payment processed successfully.",
                "record_id": record.id,
                "bales_sold": bales_to_sell,
                "bale_size": bale_size,
                "unit_price": str(BALE_PRICE),
                "amount_paid": str(amount_due),
                "remaining_bales": remaining,
            },
            status=status.HTTP_201_CREATED,
        )


class ProcessSizedBaleSaleAPIView(APIView):
    def post(self, request):
        raw_bales = request.data.get("number_of_bales")
        try:
            bales_needed = int(raw_bales)
        except (TypeError, ValueError):
            return Response(
                {"number_of_bales": ["Enter a valid whole number of bales."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if bales_needed <= 0:
            return Response(
                {"number_of_bales": ["Number of bales must be greater than 0."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            bale_size = _extract_bale_size(request.data)
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        sale_type = str(request.data.get("sale_type") or "paid").strip().lower()
        if sale_type not in ("paid", "unpaid", "credit"):
            return Response(
                {"sale_type": ["Must be 'paid' or 'unpaid'."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        customer_name = str(request.data.get("customer_name") or "").strip()
        phone_number = str(request.data.get("phone_number") or "").strip()
        if sale_type != "paid":
            if not customer_name:
                return Response(
                    {"customer_name": ["Customer name is required for unpaid bales."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not phone_number:
                return Response(
                    {"phone_number": ["Phone number is required for unpaid bales."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        total_amount = _calculate_bale_total(bales_needed)
        tx_date = request.data.get("date_bought") or timezone.localdate()

        try:
            with transaction.atomic():
                remaining_for_size = _reduce_sized_bales_in_db(bales_needed, bale_size)

                record_payload = {
                    "number_of_bales": bales_needed,
                    "date_bought": tx_date,
                }
                if request.data.get("unga_bale_size"):
                    record_payload["unga_bale_size"] = request.data.get("unga_bale_size")
                if bale_size and hasattr(PaidBalesRecords, "bale_size"):
                    record_payload["bale_size"] = bale_size

                if sale_type == "paid":
                    record_payload["money_collected"] = total_amount
                    if request.data.get("payment_method"):
                        record_payload["payment_method"] = request.data.get("payment_method")
                    serializer = PaidBalesRecordsSerializer(data=record_payload)
                    serializer.is_valid(raise_exception=True)
                    sale_record = serializer.save(money_collected=total_amount)
                else:
                    record_payload["customer_name"] = customer_name
                    record_payload["phone_number"] = phone_number
                    record_payload["total_value"] = total_amount
                    serializer = RecordsOfUnpaidBalesSerializer(data=record_payload)
                    serializer.is_valid(raise_exception=True)
                    sale_record = serializer.save(
                        customer_name=customer_name,
                        phone_number=phone_number,
                        total_value=total_amount,
                    )

        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        if sale_type != "paid":
            extra = {
                "number_of_bales": sale_record.number_of_bales,
                "bale_size": bale_size,
                "customer_name": sale_record.customer_name,
                "phone_number": sale_record.phone_number,
            }
            _post_bales_credit(
                external_id=f"bales-sales-{sale_record.id}",
                total_amount=sale_record.total_value,
                transaction_date=getattr(sale_record, "date_bought", None) or tx_date,
                extra=extra,
            )

        return Response(
            {
                "processed": True,
                "sale_type": "paid" if sale_type == "paid" else "unpaid",
                "record_id": sale_record.id,
                "bale_size": bale_size,
                "bales_sold": bales_needed,
                "customer_name": getattr(sale_record, "customer_name", None),
                "phone_number": getattr(sale_record, "phone_number", None),
                "remaining_bales_for_size": remaining_for_size,
                "total_amount": str(total_amount),
            },
            status=status.HTTP_201_CREATED,
        )
from rest_framework.response import Response
from rest_framework.views import APIView


class SalesFinanceFeedAPIView(APIView):
    """Returns paid sales bale records for the finances app."""

    def get(self, request):
        start_str = request.query_params.get("start_date")
        end_str = request.query_params.get("end_date")
        start_date = parse_date(start_str) if start_str else None
        end_date = parse_date(end_str) if end_str else None

        payload = _build_sales_finance_payload(
            start_date=start_date,
            end_date=end_date,
            include_unpaid=False,
        )
        return Response(payload, status=status.HTTP_200_OK)
class SendSalesToFinancesAPIView(APIView):
    """Pick paid sales bale records and send them to the finances app."""

    def _parse_date_range(self, request):
        source = request.query_params if request.method == "GET" else request.data
        raw_start = source.get("start_date")
        raw_end = source.get("end_date")

        start_date = parse_date(str(raw_start)) if raw_start else None
        end_date = parse_date(str(raw_end)) if raw_end else None

        if raw_start and start_date is None:
            return None, None, Response(
                {"error": "Invalid start_date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if raw_end and end_date is None:
            return None, None, Response(
                {"error": "Invalid end_date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return start_date, end_date, None

    def _resolve_finances_url(self, request):
        source = request.query_params if request.method == "GET" else request.data
        return (
            source.get("target_url")
            or getattr(settings, "FINANCES_SALES_API_URL", None)
            or "http://127.0.0.1:8000/finances/api/sales-items/"
        )

    def get(self, request):
        return self.post(request)

    def post(self, request):
        start_date, end_date, error_response = self._parse_date_range(request)
        if error_response:
            return error_response

        payload = _build_sales_finance_payload(
            start_date=start_date,
            end_date=end_date,
            include_unpaid=False,
        )

        finances_url = self._resolve_finances_url(request)

        headers = {"Content-Type": "application/json"}
        api_key = getattr(settings, "FINANCES_API_KEY", None) or getattr(
            settings, "CREDIT_API_KEY", None
        )
        if api_key:
            headers["X-API-Key"] = api_key

        try:
            response = requests.post(finances_url, json=payload, headers=headers, timeout=10)
            response.raise_for_status()
            finances_response = response.json() if response.content else {"status": "received"}
        except requests.RequestException as exc:
            logger.error("Failed to send sales data to finances app (%s): %s", finances_url, exc)
            return Response(
                {
                    "sent": False,
                    "target_url": finances_url,
                    "error": str(exc),
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        cache.set(
            SALES_FINANCE_SYNC_KEY,
            {
                "synced_at": timezone.now().isoformat(),
                "target_url": finances_url,
                "record_count": len(payload["records"]),
            },
            timeout=None,
        )

        return Response(
            {
                "sent": True,
                "target_url": finances_url,
                "record_count": len(payload["records"]),
                "summary": payload["summary"],
                "finances_response": finances_response,
            },
            status=status.HTTP_200_OK,
        )