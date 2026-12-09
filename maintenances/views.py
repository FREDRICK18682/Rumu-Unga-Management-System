import json
from datetime import date
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
import requests

from inventory.models import CompanyMachinery
from .models import Maintenance

STATUS_MAP = {
    "pending": "pending",
    "in_progress": "in_progress",
    "in progress": "in_progress",
    "completed": "completed",
}


def maintenances_view(request):
    return render(request, "maintenances/maintenances.html")


def _parse_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _parse_decimal(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def _normalize_maintenance_type(raw_type, task="", repaired_part=""):
    cleaned = str(raw_type or "").strip().lower()
    if cleaned == "repair":
        return "Repair"
    if cleaned == "service":
        return "Service"
    if repaired_part or str(task or "").strip().lower().startswith("repair"):
        return "Repair"
    if str(task or "").strip().lower().startswith("service"):
        return "Service"
    return ""


def _is_received_record(record):
    if record.status == "completed":
        return True
    if record.status not in ("pending", "in_progress"):
        return False

    tech = (record.technician or "").strip().lower()
    if tech and tech != "unassigned":
        return True

    if record.maintenance_type in ("Service", "Repair") or record.date_filed is not None:
        return True

    task_lower = (record.task or "").strip().lower()
    return "— filed " in task_lower or task_lower.startswith(("repair", "service"))


def _serialize_maintenance_record(record):
    labour = record.labour_cost if record.labour_cost is not None else Decimal("0.00")
    part = record.part_cost if record.part_cost is not None else Decimal("0.00")
    total = labour + part
    record_date = (
        record.completion_date
        or record.date_filed
        or (record.updated_at.date() if record.updated_at else None)
    )

    return {
        "id": record.id,
        "machineId": record.machine_id,
        "machineName": record.machine.machinery_name if record.machine else "",
        "code": f"MCH-{record.machine_id:03d}",
        "task": record.task,
        "maintenanceType": record.maintenance_type
        or _normalize_maintenance_type("", record.task, record.repaired_part),
        "repairedPart": record.repaired_part or "",
        "dateFiled": record.date_filed.isoformat() if record.date_filed else "",
        "completionDate": record.completion_date.isoformat() if record.completion_date else "",
        "recordDate": record_date.isoformat() if record_date else "",
        "labourCost": str(labour),
        "partCost": str(part),
        "totalCost": str(total),
        "technician": record.technician or "Unassigned",
        "status": record.status,
    }


@require_GET
def maintenance_dashboard_data(request):
    all_records = list(Maintenance.objects.select_related("machine").order_by("-updated_at"))

    active_received_machine_ids = {
        r.machine_id
        for r in all_records
        if r.status in ("pending", "in_progress") and _is_received_record(r)
    }

    pending_machines = CompanyMachinery.objects.filter(
        status__in=["Under Maintenance", "Damaged"]
    ).exclude(pk__in=active_received_machine_ids)

    pending_receipt = []
    for m in pending_machines:
        latest_open = next(
            (
                r
                for r in all_records
                if r.machine_id == m.id and r.status in ("pending", "in_progress")
            ),
            None,
        )
        flagged_date = ""
        if latest_open and latest_open.date_filed:
            flagged_date = latest_open.date_filed.isoformat()
        elif latest_open and latest_open.updated_at:
            flagged_date = latest_open.updated_at.date().isoformat()
        elif m.last_serviced:
            flagged_date = m.last_serviced.isoformat()

        pending_receipt.append(
            {
                "id": m.id,
                "name": m.machinery_name,
                "code": f"MCH-{m.id:03d}",
                "inventoryStatus": m.status,
                "issue": (
                    latest_open.task
                    if latest_open and latest_open.task
                    else "Flagged from inventory — awaiting maintenance receipt"
                ),
                "flaggedDate": flagged_date,
            }
        )

    machines_data = [
        {
            "id": r.id,
            "machineId": r.machine_id,
            "name": r.machine.machinery_name,
            "code": f"MCH-{r.machine_id:03d}",
            "task": r.task,
            "maintenanceType": r.maintenance_type or _normalize_maintenance_type("", r.task, r.repaired_part),
            "dateFiled": r.date_filed.isoformat() if r.date_filed else "",
            "repairedPart": r.repaired_part or "",
            "completionDate": r.completion_date.isoformat() if r.completion_date else "",
            "labourCost": str(r.labour_cost) if r.labour_cost is not None else "",
            "partCost": str(r.part_cost) if r.part_cost is not None else "",
            "technician": r.technician or "Unassigned",
            "lastServiced": r.machine.last_serviced.isoformat() if r.machine.last_serviced else "",
            "status": r.status,
        }
        for r in all_records
        if _is_received_record(r)
    ]

    return JsonResponse(
        {
            "pendingReceipt": pending_receipt,
            "machines": machines_data,
        }
    )


@require_GET
def maintenance_export_api(request):
    """
    Returns maintenance records (optionally filtered by status, date,
    start_date, or end_date) with labour, part, and total costs.
    """
    queryset = Maintenance.objects.select_related("machine").order_by("-updated_at")

    status_filter = str(request.GET.get("status", "")).strip().lower()
    if status_filter in STATUS_MAP:
        queryset = queryset.filter(status=STATUS_MAP[status_filter])

    exact_date = parse_date(str(request.GET.get("date", "")).strip())
    start_date = parse_date(str(request.GET.get("start_date", "")).strip())
    end_date = parse_date(str(request.GET.get("end_date", "")).strip())

    results = []
    total_labour = Decimal("0.00")
    total_part = Decimal("0.00")
    total_cost = Decimal("0.00")

    for record in queryset:
        serialized = _serialize_maintenance_record(record)
        rec_date_str = serialized["recordDate"]
        rec_date = parse_date(rec_date_str) if rec_date_str else None

        if exact_date and rec_date != exact_date:
            continue
        if start_date and (not rec_date or rec_date < start_date):
            continue
        if end_date and (not rec_date or rec_date > end_date):
            continue

        labour = Decimal(serialized["labourCost"])
        part = Decimal(serialized["partCost"])
        cost = Decimal(serialized["totalCost"])

        total_labour += labour
        total_part += part
        total_cost += cost
        results.append(serialized)

    return JsonResponse(
        {
            "count": len(results),
            "summary": {
                "totalLabourCost": str(total_labour),
                "totalPartCost": str(total_part),
                "totalCost": str(total_cost),
            },
            "results": results,
        }
    )

 # The API that send data to the finance app
@csrf_exempt
@require_POST
def send_maintenance_to_financ_app(request):
    """
    Picks maintenance records and sends them via HTTP POST to another app's
    receiver endpoint configured in MAINTENANCE_TARGET_API_URL.
    """
    target_url = getattr(settings, "MAINTENANCE_TARGET_API_URL", "").strip()
    if not target_url:
        return JsonResponse(
            {"error": "MAINTENANCE_TARGET_API_URL is not configured in settings.py."},
            status=400,
        )

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        body = {}

    record_id = body.get("record_id")
    if record_id:
        records = Maintenance.objects.select_related("machine").filter(pk=record_id)
    else:
        records = Maintenance.objects.select_related("machine").order_by("-updated_at")

    payload_items = [_serialize_maintenance_record(r) for r in records]
    total_cost = sum((Decimal(item["totalCost"]) for item in payload_items), Decimal("0.00"))

    outbound_payload = {
        "source_app": "maintenances",
        "count": len(payload_items),
        "totalCost": str(total_cost),
        "records": payload_items,
    }

    try:
        resp = requests.post(target_url, json=outbound_payload, timeout=10)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return JsonResponse(
            {
                "sent": False,
                "error": f"Failed to send data to target app: {exc}",
            },
            status=502,
        )

    return JsonResponse(
        {
            "sent": True,
            "target_url": target_url,
            "count": len(payload_items),
            "totalCost": str(total_cost),
            "target_status": resp.status_code,
        }
    )


@require_POST
def receive_machine(request, machine_id):
    machine = get_object_or_404(CompanyMachinery, pk=machine_id)
    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    repaired_part = str(data.get("repaired_part", "")).strip()
    maintenance_type = _normalize_maintenance_type(
        data.get("maintenance_type"),
        task=data.get("task", ""),
        repaired_part=repaired_part,
    )
    parsed_date_filed = _parse_date(data.get("date_filed"))
    date_filed_str = (
        parsed_date_filed.isoformat()
        if parsed_date_filed
        else str(data.get("date_filed", "")).strip()
    )

    built_task = ""
    if maintenance_type:
        if maintenance_type == "Repair" and repaired_part:
            built_task = f"Repair ({repaired_part})"
        else:
            built_task = maintenance_type
        if date_filed_str:
            built_task = f"{built_task} — Filed {date_filed_str}"

    task = str(data.get("task", "")).strip() or built_task or "Inspection and repair"
    technician = str(data.get("technician", "")).strip() or "Unassigned"
    raw_status = str(data.get("status", "in_progress")).strip().lower()
    db_status = STATUS_MAP.get(raw_status, "in_progress")

    record = (
        Maintenance.objects.filter(machine=machine)
        .exclude(status="completed")
        .order_by("-id")
        .first()
    )

    if record:
        record.task = task
        if maintenance_type:
            record.maintenance_type = maintenance_type
        if parsed_date_filed:
            record.date_filed = parsed_date_filed
        record.repaired_part = repaired_part if maintenance_type == "Repair" else ""
        if "technician" in data and str(data["technician"]).strip():
            record.technician = technician
        record.status = db_status
        record.save()
    else:
        record = Maintenance.objects.create(
            machine=machine,
            task=task,
            maintenance_type=maintenance_type,
            date_filed=parsed_date_filed,
            repaired_part=repaired_part if maintenance_type == "Repair" else "",
            technician=technician,
            status=db_status,
        )

    return JsonResponse(
        {
            "id": record.id,
            "machineId": machine.id,
            "name": machine.machinery_name,
            "code": f"MCH-{machine.id:03d}",
            "task": record.task,
            "maintenanceType": record.maintenance_type,
            "dateFiled": record.date_filed.isoformat() if record.date_filed else "",
            "repairedPart": record.repaired_part,
            "technician": record.technician,
            "lastServiced": machine.last_serviced.isoformat() if machine.last_serviced else "",
            "status": record.status,
        },
        status=201,
    )


@csrf_exempt
@require_POST
def receive_under_maintenance_machine(request):
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload"}, status=400)

    machine_id = payload.get("machine_id") or payload.get("id")
    if not machine_id:
        return JsonResponse({"error": "machine_id is required"}, status=400)

    machine = get_object_or_404(CompanyMachinery, pk=machine_id)
    if machine.status not in ("Under Maintenance", "Damaged"):
        return JsonResponse(
            {"error": "Machine is not Under Maintenance or Damaged."},
            status=400,
        )

    task = str(
        payload.get("task") or f"Maintenance required for {machine.machinery_name}"
    ).strip()
    technician = str(payload.get("technician") or "Unassigned").strip()
    parsed_date_filed = _parse_date(payload.get("date_filed"))
    repaired_part = str(payload.get("repaired_part", "")).strip()
    maintenance_type = _normalize_maintenance_type(
        payload.get("maintenance_type"),
        task=task,
        repaired_part=repaired_part,
    )

    existing_open = (
        Maintenance.objects.filter(machine=machine, status__in=["pending", "in_progress"])
        .order_by("-id")
        .first()
    )

    if existing_open:
        existing_open.task = task
        if maintenance_type:
            existing_open.maintenance_type = maintenance_type
        if parsed_date_filed:
            existing_open.date_filed = parsed_date_filed
        if repaired_part:
            existing_open.repaired_part = repaired_part
        if payload.get("technician") and str(payload.get("technician")).strip().lower() != "unassigned":
            existing_open.technician = technician
        existing_open.save()
        record = existing_open
    else:
        record = Maintenance.objects.create(
            machine=machine,
            task=task,
            maintenance_type=maintenance_type,
            date_filed=parsed_date_filed,
            repaired_part=repaired_part,
            technician="Unassigned",
            status="pending",
        )

    return JsonResponse(
        {
            "synced": True,
            "maintenance_id": record.id,
            "machine_id": machine.id,
            "machinery_name": machine.machinery_name,
            "machine_status": machine.status,
            "maintenance_status": record.status,
            "task": record.task,
            "technician": record.technician,
        },
        status=200,
    )


@require_POST
def update_maintenance_status(request, record_id):
    record = get_object_or_404(Maintenance, pk=record_id)
    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    raw_status = str(data.get("status", "")).strip().lower()
    new_status = STATUS_MAP.get(raw_status)

    if not new_status:
        return JsonResponse({"error": "Invalid maintenance status."}, status=400)

    record.status = new_status
    if "technician" in data:
        record.technician = str(data["technician"]).strip()
    if "task" in data and str(data["task"]).strip():
        record.task = str(data["task"]).strip()

    if new_status == "completed":
        parsed_completion = _parse_date(data.get("completion_date"))
        if parsed_completion:
            record.completion_date = parsed_completion

        parsed_labour = _parse_decimal(data.get("labour_cost"))
        if parsed_labour is not None:
            record.labour_cost = parsed_labour

        parsed_part = _parse_decimal(data.get("part_cost"))
        if parsed_part is not None:
            record.part_cost = parsed_part

    record.save()

    return JsonResponse(
        {
            "id": record.id,
            "status": record.status,
            "completionDate": record.completion_date.isoformat() if record.completion_date else "",
            "labourCost": str(record.labour_cost) if record.labour_cost is not None else "",
            "partCost": str(record.part_cost) if record.part_cost is not None else "",
            "machine_id": record.machine_id,
            "machine_status": record.machine.status,
            "last_serviced": (
                record.machine.last_serviced.isoformat()
                if record.machine.last_serviced
                else ""
            ),
        }
    )