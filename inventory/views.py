import json
import urllib.error
import urllib.request
from django.apps import apps
import logging
import requests
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from django.conf import settings
from procurement.views import consume_bags_for_bales, consume_papers_for_bales
from .models import CompanyMachinery, UngaBale
from .serializers import CompanyMachinerySerializer, UngaInventorySerializer

PAPERS_PER_BALE_TYPE = {
    "1KG": 24,
    "2KG": 12,
}


def inventory_view(request):
    return render(request, 'inventory/inventory.html')


class UngaBalesInventoryAPIView(generics.ListCreateAPIView):
    queryset = UngaBale.objects.all()
    serializer_class = UngaInventorySerializer


class CompanyMachineryInventoryAPIView(generics.ListCreateAPIView):
    queryset = CompanyMachinery.objects.all()
    serializer_class = CompanyMachinerySerializer


def _get_bale_type_field_name():
    field_names = {f.name for f in UngaBale._meta.fields}
    for candidate in ("packets_kg", "bale_type", "bale_size"):
        if candidate in field_names:
            return candidate
    return None


def _classify_bale_type(raw_value):
    cleaned = str(raw_value or "").strip().upper().replace(" ", "")
    if cleaned in ("1KG", "1KGS"):
        return "1KG"
    if cleaned in ("2KG", "2KGS"):
        return "2KG"
    return None


def _get_maintenance_state(machine):
    """Return (accepted_for_maintenance, maintenance_completed) for a machine."""
    try:
        Maintenance = apps.get_model("maintenance", "Maintenance")
    except LookupError:
        return False, False

    records = Maintenance.objects.filter(machine=machine)
    has_any_record = records.exists()
    has_open_record = records.filter(status__in=["pending", "in_progress"]).exists()
    has_completed_record = records.filter(status="completed").exists()

    accepted_for_maintenance = has_any_record
    maintenance_completed = has_any_record and has_completed_record and not has_open_record
    return accepted_for_maintenance, maintenance_completed


def _collect_machine_info(machine, extra_data=None):
    """Gather all relevant fields and metadata for a CompanyMachinery instance."""
    extra_data = extra_data or {}
    model_fields = {
        field.name: getattr(machine, field.name)
        for field in machine._meta.fields
    }
    if "last_serviced" in model_fields and model_fields["last_serviced"] is not None:
        model_fields["last_serviced"] = model_fields["last_serviced"].isoformat()

    model_fields.update({
        "machine_id": machine.id,
        "machinery_name": machine.machinery_name,
        "status": machine.status,
        "task": str(extra_data.get("task") or f"Maintenance required for {machine.machinery_name}").strip(),
        "technician": str(extra_data.get("technician") or "Unassigned").strip(),
        "maintenance_status": str(extra_data.get("maintenance_status") or "pending").strip(),
    })
    return model_fields


def _send_under_maintenance_info_to_maintenances(request, payload):
    """Send machine info to the maintenances app API when status is Under Maintenance."""
    target_url = request.build_absolute_uri(
        reverse("maintenances:sync_under_maintenance")
    )
    req = urllib.request.Request(
        url=target_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


# An API to sum 1KG and 2KG bales separately from the store
def set_bales_stock(request):
    bale_type_field = _get_bale_type_field_name()
    bales_1kg = 0
    bales_2kg = 0
    total_bales = 0

    for bale in UngaBale.objects.all():
        count = int(bale.number_of_bales or 0)
        total_bales += count
        raw_type = getattr(bale, bale_type_field, "") if bale_type_field else ""
        bale_kind = _classify_bale_type(raw_type)
        if bale_kind == "1KG":
            bales_1kg += count
        elif bale_kind == "2KG":
            bales_2kg += count

    return JsonResponse({
        'bales_1kg': bales_1kg,
        'bales_2kg': bales_2kg,
        'bales_stock': total_bales,
    })


# An API to display the machines owned by the company
def get_machinary_list(request):
    machines = CompanyMachinery.objects.all()
    machinary_list = []
    for m in machines:
        accepted, completed = _get_maintenance_state(m)
        machinary_list.append({
            'id': m.id,
            'machinery_name': m.machinery_name,
            'status': m.status,
            'last_serviced': m.last_serviced.isoformat() if m.last_serviced else None,
            'accepted_for_maintenance': accepted,
            'maintenance_completed': completed,
        })
    return JsonResponse({'machinary': machinary_list})


# An API to update the company machinery records and forward info when Under Maintenance
@require_http_methods(["PUT", "PATCH"])
def update_companymachinery(request, pk):
    try:
        machine = get_object_or_404(CompanyMachinery, pk=pk)
        data = json.loads(request.body)

        if 'machinery_name' in data and data['machinery_name'] is not None:
            cleaned_name = str(data['machinery_name']).strip()
            if cleaned_name:
                machine.machinery_name = cleaned_name

        if 'status' in data and data['status'] is not None:
            new_status = str(data['status']).strip()
            valid_statuses = {choice[0] for choice in CompanyMachinery.STATUS_CHOICES}
            if new_status not in valid_statuses:
                return JsonResponse({'error': 'Invalid machine status'}, status=400)

            accepted, completed = _get_maintenance_state(machine)
            if new_status == 'Operational' and not (accepted and completed):
                return JsonResponse(
                    {
                        'error': (
                            'Operational status can only be set after the machine is '
                            'accepted for maintenance and completed in the maintenance app.'
                        )
                    },
                    status=400,
                )

            machine.status = new_status

        machine.save()

        maintenance_sync = None
        maintenance_sync_warning = None

        # Check if machine status is Under Maintenance, gather info, and send to maintenances app API
        if machine.status == 'Under Maintenance':
            machine_payload = _collect_machine_info(machine, extra_data=data)
            try:
                maintenance_sync = _send_under_maintenance_info_to_maintenances(
                    request, machine_payload
                )
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as sync_err:
                maintenance_sync_warning = str(sync_err)

        response_data = {
            'message': 'Machinery updated successfully',
            'id': machine.id,
            'machinery_name': machine.machinery_name,
            'status': machine.status,
            'maintenance_sync': maintenance_sync,
        }
        if maintenance_sync_warning:
            response_data['maintenance_sync_warning'] = maintenance_sync_warning

        return JsonResponse(response_data, status=200)

    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)


def _normalize_bale_type(data):
    raw_type = (
        data.get("bale_type")
        or data.get("bale_size")
        or data.get("packets_kg")
        or ""
    )
    cleaned = str(raw_type).strip().upper().replace(" ", "")
    if cleaned in ("1KG", "1KGS"):
        return "1KG"
    if cleaned in ("2KG", "2KGS"):
        return "2KG"
    raise ValidationError(
        {"bale_type": "Invalid bale type. Must be '1KG' or '2KG'."}
    )


class ProcessBalePapersAPIView(APIView):
    def post(self, request):
        raw_bales = request.data.get("number_of_bales")
        try:
            number_of_bales = int(raw_bales)
        except (TypeError, ValueError):
            raise ValidationError(
                {"number_of_bales": "Enter a valid whole number of bales."}
            )

        if number_of_bales <= 0:
            raise ValidationError(
                {"number_of_bales": "Number of bales must be greater than 0."}
            )

        bale_type = _normalize_bale_type(request.data)
        expected_papers_used = number_of_bales * PAPERS_PER_BALE_TYPE[bale_type]

        try:
            paper_result = consume_papers_for_bales(
                number_of_bales=number_of_bales,
                bale_type=bale_type,
                date_used=request.data.get("date_bought"),
            )
            bag_result = consume_bags_for_bales(number_of_bales=number_of_bales)
        except ValueError as exc:
            raise ValidationError({"stock": str(exc)})

        return Response(
            {
                "message": f"{bale_type} bale paper and bag stock updated successfully.",
                "number_of_bales": number_of_bales,
                "bale_type": bale_type,
                "papers_per_bale": PAPERS_PER_BALE_TYPE[bale_type],
                "papers_used": expected_papers_used,
                "remaining_paper_stock": paper_result["remaining_stock"],
                "bags_used": bag_result["bags_used"],
                "remaining_bag_stock": bag_result["remaining_stock"],
                "paper_deduction": paper_result,
                "bag_deduction": bag_result,
            },
            status=status.HTTP_200_OK,
        )
logger = logging.getLogger(__name__)
class BaleStockTotalsAPIView(APIView):
    def _compute_bale_totals(self):
        bale_type_field = _get_bale_type_field_name()
        bales_1kg = 0
        bales_2kg = 0
        total_bales = 0

        for bale in UngaBale.objects.all():
            count = int(bale.number_of_bales or 0)
            total_bales += count

            raw_type = getattr(bale, bale_type_field, "") if bale_type_field else ""
            bale_kind = _classify_bale_type(raw_type)

            if bale_kind == "1KG":
                bales_1kg += count
            elif bale_kind == "2KG":
                bales_2kg += count

        return {
            "bales_1kg": bales_1kg,
            "bales_2kg": bales_2kg,
            "bales_stock": total_bales,
        }

    def _forward_to_target_app(self, payload):
        target_url = getattr(settings, "SALES_BALE_STOCK_URL", None)
        if not target_url:
            return False, "SALES_BALE_STOCK_URL is not configured in settings.py."

        headers = {"Content-Type": "application/json"}
        api_key = getattr(settings, "SALES_API_KEY", None)
        if api_key:
            headers["X-API-Key"] = api_key

        try:
            response = requests.post(target_url, json=payload, headers=headers, timeout=5)
            response.raise_for_status()
            return True, response.json() if response.content else {"status": "sent"}
        except requests.RequestException as exc:
            logger.error("Failed to send bale stock totals to target app: %s", exc)
            return False, str(exc)

    def get(self, request):
        totals = self._compute_bale_totals()
        sent, detail = self._forward_to_target_app(totals)
        return Response(
            {
                **totals,
                "sent_to_target_app": sent,
                "target_app_response": detail,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        totals = self._compute_bale_totals()
        sent, detail = self._forward_to_target_app(totals)
        if not sent:
            return Response(
                {
                    **totals,
                    "sent_to_target_app": False,
                    "error": detail,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                **totals,
                "sent_to_target_app": True,
                "target_app_response": detail,
            },
            status=status.HTTP_200_OK,
        )