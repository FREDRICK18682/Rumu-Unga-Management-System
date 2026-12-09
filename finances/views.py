from datetime import date as dt_date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render
from django.utils import timezone
import requests
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

FINANCE_SALES_RECORDS_KEY = "fincore_finance_sales_records_v1"
FINANCE_MAINTENANCE_RECORDS_KEY = "fincore_finance_maintenance_records_v1"
FINANCE_CREDIT_RECORDS_KEY = "fincore_finance_credit_records_v1"


def finances_view(request):
    return render(request, "finances/finances.html")


def _parse_iso_date(raw_value, param_name):
    if not raw_value:
        return None
    try:
        return dt_date.fromisoformat(str(raw_value).strip()[:10])
    except ValueError:
        raise ValueError(f"Invalid {param_name} '{raw_value}'. Expected YYYY-MM-DD.")


def _parse_decimal(raw_cost):
    if raw_cost is None or str(raw_cost).strip() == "":
        return Decimal("0.00")
    try:
        return Decimal(str(raw_cost).strip())
    except (TypeError, ValueError, InvalidOperation):
        return Decimal("0.00")


def _parse_int(raw_val):
    if raw_val is None or str(raw_val).strip() == "":
        return 0
    try:
        return int(Decimal(str(raw_val).strip()))
    except (TypeError, ValueError, InvalidOperation):
        return 0


def _to_num(val) -> Decimal:
    if val is None or isinstance(val, bool):
        return Decimal("0")
    try:
        dec = Decimal(str(val).replace(",", "").strip())
        return Decimal("0") if dec.is_nan() or dec.is_infinite() else dec
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _format_num_or_int(val: Decimal):
    return int(val) if val == val.to_integral_value() else float(val)


def _classify_procurement_bucket(item: dict) -> str:
    name = str(item.get("item_name") or item.get("name") or item.get("category") or "").lower()
    paper_type = str(item.get("paper_type") or item.get("type_of_papers") or "").lower()
    source = str(item.get("source_model") or "").lower()
    unit = str(item.get("unit") or "").lower()
    combined_text = f"{name} {paper_type} {source} {unit}"

    if "maize" in combined_text:
        return "maize_bag"
    if "2kg" in combined_text or "2 kg" in combined_text or "2kgs" in combined_text or paper_type == "2kg":
        return "paper_2kg"
    if "1kg" in combined_text or "1 kg" in combined_text or "1kgs" in combined_text or paper_type == "1kg":
        return "paper_1kg"
    if "paper" in combined_text:
        return "paper_1kg"
    if "bag" in combined_text or "packag" in combined_text:
        return "packaging_bag"
    return "packaging_bag"


def _normalize_bale_size(raw_value):
    normalized = str(raw_value or "").strip().upper().replace(" ", "")
    if "2KG" in normalized or normalized in ("2KGS", "2"):
        return "2KG"
    if "1KG" in normalized or normalized in ("1KGS", "1"):
        return "1KG"
    return "1KG"


def _is_paid_bale_sale(item):
    raw_status = str(item.get("status") or item.get("payment_status") or "").strip().lower()
    if raw_status in ("credit", "unpaid", "pending", "overdue", "not paid"):
        return False
    return raw_status in ("paid", "cleared", "completed")


def _extract_maintenance_date(item):
    for key in (
        "recordDate",
        "record_date",
        "completionDate",
        "completion_date",
        "dateFiled",
        "date_filed",
        "date",
    ):
        raw = item.get(key)
        if not raw:
            continue
        try:
            return dt_date.fromisoformat(str(raw).strip()[:10])
        except (TypeError, ValueError):
            continue
    return None


def _extract_maintenance_cost(item):
    for key in ("totalCost", "total_cost", "cost", "amount"):
        if item.get(key) not in (None, ""):
            return _parse_decimal(item.get(key))
    labour = _parse_decimal(item.get("labourCost") if item.get("labourCost") is not None else item.get("labour_cost"))
    part = _parse_decimal(item.get("partCost") if item.get("partCost") is not None else item.get("part_cost"))
    return labour + part


def _normalize_maintenance_record(item, idx=0):
    rec_date = _extract_maintenance_date(item) or timezone.localdate()
    labour_val = _parse_decimal(
        item.get("labourCost") if item.get("labourCost") is not None else item.get("labour_cost")
    )
    part_val = _parse_decimal(
        item.get("partCost") if item.get("partCost") is not None else item.get("part_cost")
    )
    cost_val = _extract_maintenance_cost(item)

    return {
        "id": item.get("id", idx + 1),
        "machine_id": item.get("machineId", item.get("machine_id")),
        "machine_name": item.get("machineName", item.get("machine_name") or item.get("name", "")),
        "code": item.get("code", ""),
        "task": item.get("task", ""),
        "maintenance_type": item.get("maintenanceType", item.get("maintenance_type", "")),
        "technician": item.get("technician", "Unassigned"),
        "status": item.get("status", ""),
        "date": rec_date.isoformat(),
        "date_filed": item.get("dateFiled") or item.get("date_filed") or rec_date.isoformat(),
        "completion_date": item.get("completionDate") or item.get("completion_date") or "",
        "labour_cost": str(labour_val),
        "part_cost": str(part_val),
        "cost": str(cost_val),
    }


def _fetch_maintenance_feed(effective_start=None, effective_end=None):
    base_url = getattr(
        settings,
        "MAINTENANCE_FINANCE_API_URL",
        "http://127.0.0.1:8000/maintenances/api/export/",
    )
    params = {}
    if effective_start:
        params["start_date"] = effective_start.isoformat()
    if effective_end:
        params["end_date"] = effective_end.isoformat()

    url = f"{base_url}?{urlencode(params)}" if params else base_url
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        payload = resp.json()
        raw_items = (
            payload.get("results", payload.get("records", payload.get("items", [])))
            if isinstance(payload, dict)
            else payload
        )
        return [
            _normalize_maintenance_record(item, idx=i)
            for i, item in enumerate(raw_items or [])
            if isinstance(item, dict)
        ]
    except requests.RequestException:
        return []


def _summarize_maintenance_records(records, *, exact_date=None, start_date=None, end_date=None):
    matched_records = []
    total_amount = Decimal("0.00")

    for idx, item in enumerate(records or []):
        if not isinstance(item, dict):
            continue
        rec = _normalize_maintenance_record(item, idx=idx)
        try:
            rec_date = dt_date.fromisoformat(str(rec.get("date"))[:10])
        except (TypeError, ValueError):
            continue

        if exact_date and rec_date != exact_date:
            continue
        if start_date and rec_date < start_date:
            continue
        if end_date and rec_date > end_date:
            continue

        cost_val = _parse_decimal(rec.get("cost", "0.00"))
        total_amount += cost_val
        matched_records.append(rec)

    matched_records.sort(key=lambda r: r["date"], reverse=True)

    return {
        "query": {
            "date": exact_date.isoformat() if exact_date else None,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        },
        "total_cost": str(total_amount.quantize(Decimal("0.01"))),
        "count": len(matched_records),
        "records": matched_records,
    }


def _normalize_sales_record(item, idx=0):
    raw_date = (
        item.get("date")
        or item.get("date_sold")
        or item.get("sold_date")
        or item.get("date_bought")
        or item.get("transaction_date")
        or item.get("created_at")
    )
    try:
        rec_date = dt_date.fromisoformat(str(raw_date).strip()[:10])
    except (TypeError, ValueError):
        rec_date = timezone.localdate()

    bale_size = _normalize_bale_size(
        item.get("bale_size")
        or item.get("unga_bale_size")
        or item.get("bale_type")
        or item.get("bale")
        or item.get("pack_size")
    )
    bale_type = item.get("bale_type") or f"{bale_size} Bales"

    raw_bales = next(
        (
            item.get(k)
            for k in (
                "number_of_bales",
                "bales_sold",
                "balesCount",
                "bales_count",
                "bales",
                "quantity",
                "qty",
            )
            if item.get(k) is not None
        ),
        0,
    )
    bales_count = _parse_int(raw_bales)

    raw_amount = next(
        (
            item.get(k)
            for k in (
                "amount",
                "money_collected",
                "total_value",
                "total_amount",
                "total",
                "price",
            )
            if item.get(k) is not None
        ),
        "0.00",
    )
    amount_val = _parse_decimal(raw_amount)

    is_paid = _is_paid_bale_sale(item)
    normalized_status = (
        "Paid"
        if is_paid
        else (str(item.get("status") or item.get("payment_status") or "Credit").strip() or "Credit")
    )

    external_id = str(
        item.get("external_id")
        or f"{item.get('source_model', 'sales')}-{item.get('source_id') or item.get('id') or idx + 1}"
    )

    return {
        "external_id": external_id,
        "source_model": item.get("source_model", "SalesAPI"),
        "source_id": item.get("source_id", item.get("id")),
        "customer": item.get("customer") or item.get("customer_name") or item.get("party") or "Sales Customer",
        "date": rec_date.isoformat(),
        "bale_size": bale_size,
        "bale_type": bale_type,
        "number_of_bales": bales_count,
        "bales_sold": bales_count,
        "status": normalized_status,
        "amount": str(amount_val.quantize(Decimal("0.01"))),
        "is_paid": is_paid,
    }


def _summarize_sales_records(records, *, exact_date=None, start_date=None, end_date=None):
    paid_records = []
    bales_1kg_sold = 0
    bales_2kg_sold = 0
    money_1kg_collected = Decimal("0.00")
    money_2kg_collected = Decimal("0.00")
    total_money_collected = Decimal("0.00")

    for rec in records:
        if not _is_paid_bale_sale(rec):
            continue

        try:
            rec_date = dt_date.fromisoformat(str(rec.get("date"))[:10])
        except (TypeError, ValueError):
            continue

        if exact_date and rec_date != exact_date:
            continue
        if start_date and rec_date < start_date:
            continue
        if end_date and rec_date > end_date:
            continue

        bale_size = _normalize_bale_size(rec.get("bale_size") or rec.get("bale_type"))
        bales_count = _parse_int(
            rec.get("number_of_bales")
            if rec.get("number_of_bales") is not None
            else rec.get("bales_sold") or 0
        )
        amount_val = _parse_decimal(rec.get("amount") or "0.00")

        total_money_collected += amount_val
        if bale_size == "2KG":
            bales_2kg_sold += bales_count
            money_2kg_collected += amount_val
        else:
            bales_1kg_sold += bales_count
            money_1kg_collected += amount_val

        paid_records.append({
            "external_id": rec.get("external_id"),
            "source_model": rec.get("source_model", "SalesAPI"),
            "source_id": rec.get("source_id"),
            "customer": rec.get("customer") or "Sales Customer",
            "date": rec_date.isoformat(),
            "bale_size": bale_size,
            "bale_type": rec.get("bale_type") or f"{bale_size} Bales",
            "number_of_bales": bales_count,
            "bales_sold": bales_count,
            "status": "Paid",
            "amount": str(amount_val.quantize(Decimal("0.01"))),
        })

    paid_records.sort(key=lambda r: r["date"], reverse=True)
    total_bales_sold = bales_1kg_sold + bales_2kg_sold

    return {
        "query": {
            "date": exact_date.isoformat() if exact_date else None,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        },
        "money_1kg_collected": str(money_1kg_collected.quantize(Decimal("0.01"))),
        "money_2kg_collected": str(money_2kg_collected.quantize(Decimal("0.01"))),
        "total_money_collected": str(total_money_collected.quantize(Decimal("0.01"))),
        "bales_1kg_sold": bales_1kg_sold,
        "bales_2kg_sold": bales_2kg_sold,
        "total_bales_sold": total_bales_sold,
        "count": len(paid_records),
        "records": paid_records,
    }


def _fetch_sales_feed(effective_start=None, effective_end=None):
    sales_feed_url = getattr(settings, "SALES_FINANCE_API_URL", None)
    if not sales_feed_url:
        return []

    params = {"include_unpaid": "false"}
    if effective_start:
        params["start_date"] = effective_start.isoformat()
    if effective_end:
        params["end_date"] = effective_end.isoformat()

    url = f"{sales_feed_url}?{urlencode(params)}"
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, list):
            raw_items = payload
        elif isinstance(payload, dict):
            raw_items = (
                payload.get("records")
                or payload.get("results")
                or payload.get("items")
                or []
            )
        else:
            raw_items = []
        return [
            _normalize_sales_record(item, idx=i)
            for i, item in enumerate(raw_items)
            if isinstance(item, dict)
        ]
    except requests.RequestException:
        return []


def _filter_sales_records(records, *, exact_date=None, start_date=None, end_date=None):
    effective_start = start_date or exact_date
    effective_end = end_date or exact_date
    if not effective_start and not effective_end:
        return [r for r in (records or []) if isinstance(r, dict)]

    matched = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        raw_date = (
            rec.get("date")
            or rec.get("sale_date")
            or rec.get("date_sold")
            or rec.get("sold_date")
            or rec.get("created_at")
        )
        if not raw_date:
            continue
        try:
            rec_date = dt_date.fromisoformat(str(raw_date).strip()[:10])
        except (TypeError, ValueError):
            continue

        if effective_start and rec_date < effective_start:
            continue
        if effective_end and rec_date > effective_end:
            continue
        matched.append(rec)

    return matched


# API that receives data from the procurement app
class FinanceProcurementSyncAPIView(APIView):
    """
    Fetches MaizeProcurement and PackagingProcurement data from
    ProcurementFinanceAPIView, filters strictly to the queried date/range,
    computes money spent and stock count for 1kg papers, 2kg papers,
    packaging bags, and maize bags, and returns the matching items.

    Optional query params:
- date: YYYY-MM-DD (exact date bought)
- start_date: YYYY-MM-DD (inclusive start date)
- end_date: YYYY-MM-DD (inclusive end date)
    """

    def get(self, request):
        exact_date_str = request.query_params.get("date")
        start_date_str = request.query_params.get("start_date")
        end_date_str = request.query_params.get("end_date")

        try:
            exact_date = _parse_iso_date(exact_date_str, "date")
            start_date = _parse_iso_date(start_date_str, "start_date")
            end_date = _parse_iso_date(end_date_str, "end_date")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        effective_start = start_date or exact_date
        effective_end = end_date or exact_date

        base_url = getattr(
            settings,
            "PROCUREMENT_FINANCE_API_URL",
            "http://127.0.0.1:8000/procurement/api/finance-feed/",
        )

        params = {}
        if effective_start:
            params["start_date"] = effective_start.isoformat()
        if effective_end:
            params["end_date"] = effective_end.isoformat()

        url = f"{base_url}?{urlencode(params)}" if params else base_url

        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            return Response(
                {
                    "detail": "Failed to fetch data from ProcurementFinanceAPIView.",
                    "error": str(exc),
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        raw_items = payload.get("results", payload.get("records", [])) if isinstance(payload, dict) else payload
        filtered_items = []
        total_amount = Decimal("0.00")

        buckets = {
            "paper_1kg": {"money": Decimal("0.00"), "store": Decimal("0")},
            "paper_2kg": {"money": Decimal("0.00"), "store": Decimal("0")},
            "packaging_bag": {"money": Decimal("0.00"), "store": Decimal("0")},
            "maize_bag": {"money": Decimal("0.00"), "store": Decimal("0")},
        }

        for item in raw_items or []:
            if not isinstance(item, dict):
                continue
            item_date_str = item.get("date_bought") or item.get("date")
            try:
                item_date = dt_date.fromisoformat(str(item_date_str)[:10])
            except (TypeError, ValueError):
                continue

            if exact_date and item_date != exact_date:
                continue
            if start_date and item_date < start_date:
                continue
            if end_date and item_date > end_date:
                continue

            cost_val = _parse_decimal(item.get("cost", "0.00"))
            qty_val = _to_num(item.get("number_of_items", 0))
            total_amount += cost_val

            bucket_key = _classify_procurement_bucket(item)
            buckets[bucket_key]["money"] += cost_val
            buckets[bucket_key]["store"] += qty_val

            filtered_items.append({
                "id": item.get("id"),
                "date_bought": item_date.isoformat(),
                "item_name": item.get("item_name"),
                "number_of_items": item.get("number_of_items", 0),
                "unit": item.get("unit", ""),
                "cost": str(cost_val),
                "source_model": item.get("source_model"),
                "source_id": item.get("source_id"),
            })

        return Response(
            {
                "query": {
                    "date": exact_date.isoformat() if exact_date else None,
                    "start_date": start_date.isoformat() if start_date else None,
                    "end_date": end_date.isoformat() if end_date else None,
                },
                "total_cost": str(total_amount),
                "money_1kg_paper": str(buckets["paper_1kg"]["money"].quantize(Decimal("0.01"))),
                "stock_1kg_paper": _format_num_or_int(buckets["paper_1kg"]["store"]),
                "money_2kg_paper": str(buckets["paper_2kg"]["money"].quantize(Decimal("0.01"))),
                "stock_2kg_paper": _format_num_or_int(buckets["paper_2kg"]["store"]),
                "money_packaging_bag": str(buckets["packaging_bag"]["money"].quantize(Decimal("0.01"))),
                "stock_packaging_bag": _format_num_or_int(buckets["packaging_bag"]["store"]),
                "money_maize_bag": str(buckets["maize_bag"]["money"].quantize(Decimal("0.01"))),
                "stock_maize_bag": _format_num_or_int(buckets["maize_bag"]["store"]),
                "count": len(filtered_items),
                "items": filtered_items,
            },
            status=status.HTTP_200_OK,
        )


# API that receives data from the maintenances app
class FinanceMaintenanceSyncAPIView(APIView):
    """
    Receives maintenance records via POST (and sums money spent) or returns
    filtered maintenance records and total_cost via GET.

    Optional query params on GET:
- date: YYYY-MM-DD (exact record date)
- start_date: YYYY-MM-DD (inclusive start date)
- end_date: YYYY-MM-DD (inclusive end date)
    """

    def post(self, request):
        data = request.data
        if isinstance(data, list):
            raw_records = data
        elif isinstance(data, dict):
            raw_records = (
                data.get("records")
                or data.get("results")
                or data.get("items")
                or (
                    [data]
                    if any(
                        k in data
                        for k in (
                            "cost",
                            "total_cost",
                            "totalCost",
                            "labourCost",
                            "partCost",
                            "task",
                            "machine_name",
                            "machineName",
                        )
                    )
                    else []
                )
            )
        else:
            raw_records = []

        normalized = [
            _normalize_maintenance_record(item, idx=i)
            for i, item in enumerate(raw_records)
            if isinstance(item, dict)
        ]
        cache.set(FINANCE_MAINTENANCE_RECORDS_KEY, normalized, timeout=None)

        summary = _summarize_maintenance_records(normalized)
        return Response(
            {
                "received": True,
                **summary,
            },
            status=status.HTTP_200_OK,
        )

    def get(self, request):
        exact_date_str = request.query_params.get("date")
        start_date_str = request.query_params.get("start_date")
        end_date_str = request.query_params.get("end_date")

        try:
            exact_date = _parse_iso_date(exact_date_str, "date")
            start_date = _parse_iso_date(start_date_str, "start_date")
            end_date = _parse_iso_date(end_date_str, "end_date")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        effective_start = start_date or exact_date
        effective_end = end_date or exact_date

        records = cache.get(FINANCE_MAINTENANCE_RECORDS_KEY)
        if not records:
            records = _fetch_maintenance_feed(effective_start, effective_end)
            if records:
                cache.set(FINANCE_MAINTENANCE_RECORDS_KEY, records, timeout=None)

        summary = _summarize_maintenance_records(
            records,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        return Response(summary, status=status.HTTP_200_OK)

# APi which recives data from th sales app
class FinanceSalesSyncAPIView(APIView):
    """Receives sales records via POST and returns them via GET for the frontend."""

    def post(self, request):
        data = request.data
        if isinstance(data, list):
            records = data
        elif isinstance(data, dict):
            records = (
                data.get("records")
                or data.get("paid_records")
                or data.get("results")
                or data.get("items")
                or []
            )
        else:
            records = []

        cache.set(FINANCE_SALES_RECORDS_KEY, records, timeout=None)
        return Response({"received": True, "records": records}, status=status.HTTP_200_OK)

    def get(self, request):
        try:
            exact_date = _parse_iso_date(request.query_params.get("date"), "date")
            start_date = _parse_iso_date(request.query_params.get("start_date"), "start_date")
            end_date = _parse_iso_date(request.query_params.get("end_date"), "end_date")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        effective_start = start_date or exact_date
        effective_end = end_date or exact_date

        records = cache.get(FINANCE_SALES_RECORDS_KEY)
        if not records:
            records = _fetch_sales_feed(effective_start, effective_end)
            if records:
                cache.set(FINANCE_SALES_RECORDS_KEY, records, timeout=None)

        records = _filter_sales_records(
            records,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )

        bales_1kg = Decimal("0")
        money_1kg = Decimal("0")
        bales_2kg = Decimal("0")
        money_2kg = Decimal("0")

        for rec in records:
            qty = _to_num(
                rec.get("bales_sold")
                if rec.get("bales_sold") is not None
                else (
                    rec.get("number_of_bales")
                    if rec.get("number_of_bales") is not None
                    else (rec.get("bales") or rec.get("quantity") or 0)
                )
            )
            amt = _to_num(
                rec.get("amount_paid")
                if rec.get("amount_paid") is not None
                else (rec.get("total_amount") if rec.get("total_amount") is not None else (rec.get("amount") or 0))
            )
            size = str(rec.get("bale_size") or rec.get("bale_type") or rec.get("weight_kg") or "").lower()

            if "2" in size:
                bales_2kg += qty
                money_2kg += amt
            else:
                bales_1kg += qty
                money_1kg += amt

        total_bales = bales_1kg + bales_2kg
        total_money = money_1kg + money_2kg

        return Response(
            {
                "money_1kg_collected": float(money_1kg),
                "money_2kg_collected": float(money_2kg),
                "total_money_collected": float(total_money),
                "bales_1kg_sold": int(bales_1kg) if bales_1kg == bales_1kg.to_integral_value() else float(bales_1kg),
                "bales_2kg_sold": int(bales_2kg) if bales_2kg == bales_2kg.to_integral_value() else float(bales_2kg),
                "total_bales_sold": int(total_bales) if total_bales == total_bales.to_integral_value() else float(total_bales),
                "records": records,
            },
            status=status.HTTP_200_OK,
        )

def _to_num(value):
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        cleaned = str(value).replace(",", "").strip()
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _parse_iso_date(raw_val, field_name):
    if not raw_val:
        return None
    s = str(raw_val).strip()
    try:
        return dt_date.fromisoformat(s[:10])
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name} '{raw_val}'. Use YYYY-MM-DD.") from exc


def _extract_credit_date(rec):
    raw_date = (
        rec.get("date")
        or rec.get("credit_date")
        or rec.get("transaction_date")
        or rec.get("sale_date")
        or rec.get("created_at")
    )
    if not raw_date:
        return None
    try:
        return dt_date.fromisoformat(str(raw_date).strip()[:10])
    except (TypeError, ValueError):
        return None


def _normalize_credit_item(rec, idx=0):
    orig_val = _to_num(
        rec.get("original_amount")
        if rec.get("original_amount") is not None
        else (
            rec.get("originalAmount")
            if rec.get("originalAmount") is not None
            else (rec.get("total_amount") if rec.get("total_amount") is not None else (rec.get("amount") or 0))
        )
    )
    paid_val = _to_num(
        rec.get("paid_so_far")
        if rec.get("paid_so_far") is not None
        else (
            rec.get("paidSoFar")
            if rec.get("paidSoFar") is not None
            else (rec.get("paid_amount") if rec.get("paid_amount") is not None else (rec.get("paid") or 0))
        )
    )
    raw_bal = rec.get("balance")
    if raw_bal is not None and str(raw_bal).strip() != "":
        bal_val = max(Decimal("0"), _to_num(raw_bal))
    else:
        bal_val = max(Decimal("0"), orig_val - paid_val)

    raw_status = str(rec.get("status") or "").strip().lower()
    if raw_status in ("paid", "cleared", "completed", "settled") or bal_val <= Decimal("0"):
        status_label = "Paid"
    elif raw_status in ("partial",):
        status_label = "Partial"
    else:
        status_label = "Outstanding"

    parsed_date = _extract_credit_date(rec)
    date_str = parsed_date.isoformat() if parsed_date else ""

    return {
        "id": rec.get("id", idx + 1),
        "date": date_str,
        "customer_name": str(
            rec.get("customer_name") or rec.get("customerName") or rec.get("customer") or rec.get("name") or "—"
        ).strip(),
        "phone_number": str(
            rec.get("phone_number") or rec.get("phoneNumber") or rec.get("phone") or "—"
        ).strip(),
        "source": str(
            rec.get("source") or rec.get("sources") or rec.get("source_type") or "Credit"
        ).strip(),
        "original_amount": float(orig_val),
        "paid_so_far": float(paid_val),
        "balance": float(bal_val),
        "status": status_label,
    }


def _filter_credit_records(records, *, exact_date=None, start_date=None, end_date=None):
    effective_start = start_date or exact_date
    effective_end = end_date or exact_date
    if not effective_start and not effective_end:
        return [r for r in (records or []) if isinstance(r, dict)]

    matched = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        rec_date = _extract_credit_date(rec)
        if not rec_date:
            continue
        if effective_start and rec_date < effective_start:
            continue
        if effective_end and rec_date > effective_end:
            continue
        matched.append(rec)

    return matched


def _compute_credit_sums(records):
    outstanding_credit = Decimal("0")
    cleared_credit = Decimal("0")
    outstanding_count = 0
    cleared_count = 0

    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        orig = _to_num(rec.get("original_amount"))
        paid = _to_num(rec.get("paid_so_far"))
        bal = _to_num(rec.get("balance"))

        if rec.get("status") == "Paid":
            cleared_credit += paid if paid > Decimal("0") else orig
            cleared_count += 1
        else:
            outstanding_credit += bal
            outstanding_count += 1

    return {
        "outstanding_credit": float(outstanding_credit),
        "paid_credit": float(cleared_credit),
        "cleared_credit": float(cleared_credit),
        "outstanding_count": outstanding_count,
        "paid_count": cleared_count,
        "cleared_count": cleared_count,
        "count": len(records or []),
    }


class FinanceCreditSyncAPIView(APIView):
    """Receives credit data, sums outstanding & cleared credit, and serves data to the frontend."""

    def post(self, request):
        data = request.data
        if isinstance(data, list):
            raw_records = data
        elif isinstance(data, dict):
            raw_records = (
                data.get("records")
                or data.get("credits")
                or data.get("results")
                or data.get("items")
                or []
            )
        else:
            raw_records = []

        normalized = [
            _normalize_credit_item(item, idx=i)
            for i, item in enumerate(raw_records)
            if isinstance(item, dict)
        ]
        normalized.sort(key=lambda r: r.get("date") or "", reverse=True)
        cache.set(FINANCE_CREDIT_RECORDS_KEY, normalized, timeout=None)

        sums = _compute_credit_sums(normalized)
        return Response(
            {
                "received": True,
                **sums,
                "records": normalized,
            },
            status=status.HTTP_200_OK,
        )

    def get(self, request):
        try:
            exact_date = _parse_iso_date(request.query_params.get("date"), "date")
            start_date = _parse_iso_date(request.query_params.get("start_date"), "start_date")
            end_date = _parse_iso_date(request.query_params.get("end_date"), "end_date")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        records = cache.get(FINANCE_CREDIT_RECORDS_KEY) or []
        filtered = _filter_credit_records(
            records,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        filtered.sort(key=lambda r: r.get("date") or "", reverse=True)

        sums = _compute_credit_sums(filtered)
        return Response(
            {
                **sums,
                "records": filtered,
            },
            status=status.HTTP_200_OK,
        )