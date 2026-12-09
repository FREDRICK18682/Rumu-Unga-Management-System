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

FINANCE_SALES_RECORDS_KEY = "finance_synced_sales_records"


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


# API that receives data from the procurement app
class FinanceProcurementSyncAPIView(APIView):
    """
    Fetches MaizeProcurement and PackagingProcurement (papers) data from
    ProcurementFinanceAPIView, filters strictly to the queried date/range,
    and sums the money (cost) for the matching items.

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
            total_amount += cost_val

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
                "count": len(filtered_items),
                "items": filtered_items,
            },
            status=status.HTTP_200_OK,
        )


# API that receives data from the maintenances app
class FinanceMaintenanceSyncAPIView(APIView):
    """
    Fetches maintenance records from the maintenances app export API,
    filters strictly to the queried date/range, sums total maintenance cost,
    and returns the matching records sorted by date.

    Optional query params:
- date: YYYY-MM-DD (exact record date)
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
        except requests.RequestException as exc:
            return Response(
                {
                    "detail": "Failed to fetch data from maintenances export API.",
                    "error": str(exc),
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        raw_items = (
            payload.get("results", payload.get("records", []))
            if isinstance(payload, dict)
            else payload
        )
        matched_records = []
        total_amount = Decimal("0.00")

        for item in raw_items or []:
            if not isinstance(item, dict):
                continue
            rec_date = _extract_maintenance_date(item)
            if not rec_date:
                continue

            if exact_date and rec_date != exact_date:
                continue
            if start_date and rec_date < start_date:
                continue
            if end_date and rec_date > end_date:
                continue

            labour_val = _parse_decimal(
                item.get("labourCost") if item.get("labourCost") is not None else item.get("labour_cost")
            )
            part_val = _parse_decimal(
                item.get("partCost") if item.get("partCost") is not None else item.get("part_cost")
            )
            cost_val = _extract_maintenance_cost(item)
            total_amount += cost_val

            matched_records.append({
                "id": item.get("id"),
                "machine_id": item.get("machineId", item.get("machine_id")),
                "machine_name": item.get("machineName", item.get("machine_name") or item.get("name", "")),
                "code": item.get("code", ""),
                "task": item.get("task", ""),
                "maintenance_type": item.get("maintenanceType", item.get("maintenance_type", "")),
                "technician": item.get("technician", "Unassigned"),
                "status": item.get("status", ""),
                "date": rec_date.isoformat(),
                "date_filed": item.get("dateFiled") or item.get("date_filed") or "",
                "completion_date": item.get("completionDate") or item.get("completion_date") or "",
                "labour_cost": str(labour_val),
                "part_cost": str(part_val),
                "cost": str(cost_val),
            })

        matched_records.sort(key=lambda r: r["date"], reverse=True)

        return Response(
            {
                "query": {
                    "date": exact_date.isoformat() if exact_date else None,
                    "start_date": start_date.isoformat() if start_date else None,
                    "end_date": end_date.isoformat() if end_date else None,
                },
                "total_cost": str(total_amount),
                "count": len(matched_records),
                "records": matched_records,
            },
            status=status.HTTP_200_OK,
        )


# API that receives data from the sales app and computes totals strictly for PAID bale sales
class FinanceSalesSyncAPIView(APIView):
    """
    Receives sales records pushed via POST from the sales app (or fetches them via GET),
    filters strictly to PAID bale sales (excluding credit / unpaid records), and returns:
- money_1kg_collected
- money_2kg_collected
- total_money_collected
- bales_1kg_sold, bales_2kg_sold, total_bales_sold
- records
    """

    def post(self, request):
        data = request.data
        if isinstance(data, list):
            raw_items = data
        elif isinstance(data, dict):
            raw_items = (
                data.get("records")
                or data.get("paid_records")
                or data.get("results")
                or data.get("items")
                or []
            )
        else:
            raw_items = []

        normalized_incoming = [
            _normalize_sales_record(item, idx=i)
            for i, item in enumerate(raw_items)
            if isinstance(item, dict)
        ]

        existing_by_id = {
            rec["external_id"]: rec
            for rec in (cache.get(FINANCE_SALES_RECORDS_KEY) or [])
            if isinstance(rec, dict) and rec.get("external_id")
        }
        for rec in normalized_incoming:
            existing_by_id[rec["external_id"]] = rec

        merged_records = list(existing_by_id.values())
        cache.set(FINANCE_SALES_RECORDS_KEY, merged_records, timeout=None)

        summary = _summarize_sales_records(merged_records)
        return Response(
            {
                "received": True,
                "synced_count": len(normalized_incoming),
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

        cached_records = cache.get(FINANCE_SALES_RECORDS_KEY) or []
        fetched_records = _fetch_sales_feed(effective_start, effective_end)

        merged_by_id = {}
        for rec in cached_records:
            if isinstance(rec, dict) and rec.get("external_id"):
                merged_by_id[rec["external_id"]] = rec
        for rec in fetched_records:
            if isinstance(rec, dict) and rec.get("external_id"):
                merged_by_id[rec["external_id"]] = rec

        records = list(merged_by_id.values()) if merged_by_id else (cached_records or fetched_records)

        summary = _summarize_sales_records(
            records,
            exact_date=exact_date,
            start_date=start_date,
            end_date=end_date,
        )
        return Response(summary, status=status.HTTP_200_OK)