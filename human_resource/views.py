from datetime import date as dt_date
from django.shortcuts import render
from django.utils.dateparse import parse_date
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Attendance, JobAssignment, PaymentInformation, PersonalInformation
from .serializers import (
    AttendanceSerializer,
    JobAssignmentSerializer,
    PaymentInformationSerializer,
    PersonalInformationSerializer,
)


def get_period_key_for_date(payment_basis, target_date):
    if payment_basis == "Monthly":
        return target_date.strftime("%Y-%m")
    # Daily and Per Bale roll over per day (YYYY-MM-DD)
    return target_date.isoformat()


def reset_stale_payments(reference_date=None, basis=None):
    """
    Automatically resets payment_status to 'Not Yet Paid' when the date
    or pay period has rolled past `last_reset_date` / `pay_period_key`.
    """
    ref_date = reference_date or dt_date.today()
    qs = PaymentInformation.objects.all()
    if basis:
        qs = qs.filter(payment_basis=basis)

    reset_count = 0
    for pay in qs:
        current_key = get_period_key_for_date(pay.payment_basis, ref_date)
        is_new_day = pay.last_reset_date is None or pay.last_reset_date < ref_date
        is_new_period = pay.pay_period_key != current_key
        should_reset = (
            is_new_period
            if pay.payment_basis == "Monthly"
            else (is_new_day or is_new_period)
        )

        if should_reset:
            if pay.payment_status != "Not Yet Paid":
                pay.payment_status = "Not Yet Paid"
                reset_count += 1
            pay.last_reset_date = ref_date
            pay.pay_period_key = current_key
            pay.save(
                update_fields=[
                    "payment_status",
                    "last_reset_date",
                    "pay_period_key",
                    "updated_at",
                ]
            )

    return reset_count


def humanresource_view(request):
    return render(request, "human_resource/humanresource.html")


class PersonalInformationAPIView(generics.ListCreateAPIView):
    queryset = PersonalInformation.objects.all()
    serializer_class = PersonalInformationSerializer

    def list(self, request, *args, **kwargs):
        reset_stale_payments(dt_date.today())
        return super().list(request, *args, **kwargs)


class JobAssignmentAPIView(generics.ListCreateAPIView):
    queryset = JobAssignment.objects.select_related("employee").all()
    serializer_class = JobAssignmentSerializer


class JobAssignmentDetailAPIView(generics.RetrieveUpdateAPIView):
    queryset = JobAssignment.objects.select_related("employee").all()
    serializer_class = JobAssignmentSerializer
    lookup_field = "employee__employee_id"
    lookup_url_kwarg = "employee_id"


class PaymentInformationAPIView(generics.ListCreateAPIView):
    queryset = PaymentInformation.objects.select_related("employee").all()
    serializer_class = PaymentInformationSerializer

    def list(self, request, *args, **kwargs):
        reset_stale_payments(dt_date.today())
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        today = dt_date.today()
        basis = serializer.validated_data.get("payment_basis", "Daily")
        serializer.save(
            last_reset_date=today,
            pay_period_key=get_period_key_for_date(basis, today),
        )


class PaymentInformationDetailAPIView(generics.RetrieveUpdateAPIView):
    """
    PATCH /human_resource/api/payment-information/<str:employee_id>/
    Updates payment_status (and any allowed payment fields) for an employee.
    """

    queryset = PaymentInformation.objects.select_related("employee").all()
    serializer_class = PaymentInformationSerializer
    lookup_field = "employee__employee_id"
    lookup_url_kwarg = "employee_id"

    def retrieve(self, request, *args, **kwargs):
        reset_stale_payments(dt_date.today())
        return super().retrieve(request, *args, **kwargs)

    def patch(self, request, *args, **kwargs):
        reset_stale_payments(dt_date.today())
        return super().patch(request, *args, **kwargs)


class ResetPaymentsAPIView(APIView):
    """
    POST /human_resource/api/payments/reset/
    Optional JSON body:
      { "date": "2026-11-30", "basis": "Daily", "force": true }
    """

    def post(self, request):
        raw_date = request.data.get("date")
        basis = request.data.get("basis")
        force = bool(request.data.get("force", False))

        ref_date = parse_date(str(raw_date)) if raw_date else dt_date.today()
        if raw_date and not ref_date:
            return Response(
                {"date": "Invalid date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if force:
            qs = PaymentInformation.objects.all()
            if basis:
                qs = qs.filter(payment_basis=basis)
            count = 0
            for pay in qs:
                pay.payment_status = "Not Yet Paid"
                pay.last_reset_date = ref_date
                pay.pay_period_key = get_period_key_for_date(pay.payment_basis, ref_date)
                pay.save(
                    update_fields=[
                        "payment_status",
                        "last_reset_date",
                        "pay_period_key",
                        "updated_at",
                    ]
                )
                count += 1
        else:
            count = reset_stale_payments(reference_date=ref_date, basis=basis)

        return Response(
            {
                "date": ref_date.isoformat(),
                "basis": basis or "All",
                "reset_count": count,
                "payment_status": "Not Yet Paid",
            },
            status=status.HTTP_200_OK,
        )


class AttendanceAPIView(APIView):
    """
    GET  /human_resource/api/attendance/?date=YYYY-MM-DD
    POST /human_resource/api/attendance/
         Payload: {
           "date": "2026-11-29",
           "records": [
             {"employee_id": "EMP-2QAZKRHQ", "status": "Present"},
             {"employee_id": "EMP-8841KLOP", "status": "Absent"}
           ]
         }
    """

    def get(self, request):
        raw_date = request.query_params.get("date")
        qs = Attendance.objects.select_related("employee")
        if raw_date:
            parsed = parse_date(raw_date)
            if not parsed:
                return Response(
                    {"date": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            qs = qs.filter(date=parsed)

        serializer = AttendanceSerializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        raw_date = request.data.get("date")
        records = request.data.get("records")

        attendance_date = parse_date(str(raw_date)) if raw_date else None
        if not attendance_date:
            return Response(
                {"date": "Valid date (YYYY-MM-DD) is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not isinstance(records, list) or len(records) == 0:
            return Response(
                {"records": "A non-empty list of attendance records is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        valid_statuses = dict(Attendance.STATUS_CHOICES)
        saved_records = []

        for entry in records:
            emp_id = entry.get("employee_id")
            att_status = entry.get("status")

            if att_status not in valid_statuses:
                return Response(
                    {"status": f"Invalid attendance status '{att_status}'. Use Present or Absent."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            employee = PersonalInformation.objects.filter(employee_id=emp_id).first()
            if not employee:
                return Response(
                    {"employee_id": f"Employee '{emp_id}' not found."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            obj, _ = Attendance.objects.update_or_create(
                employee=employee,
                date=attendance_date,
                defaults={"status": att_status},
            )
            saved_records.append(obj)

        serializer = AttendanceSerializer(saved_records, many=True)
        return Response(
            {
                "date": attendance_date.isoformat(),
                "saved_count": len(saved_records),
                "records": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class EmployeeDateSummaryAPIView(APIView):
    """
    GET /human_resource/api/summary/?date=YYYY-MM-DD
    Returns total staff hired on or before `date`, present staff, and staff on leave/off.
    """

    def get(self, request):
        raw_date = request.query_params.get("date")
        if raw_date:
            query_date = parse_date(raw_date)
            if not query_date:
                return Response(
                    {"date": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            query_date = dt_date.today()

        assignments = JobAssignment.objects.select_related("employee").filter(
            date_hired__lte=query_date
        )

        day_attendance = {
            att.employee.employee_id: att.status
            for att in Attendance.objects.select_related("employee").filter(date=query_date)
        }
        has_recorded_attendance = len(day_attendance) > 0

        present_staff = []
        on_leave_staff = []

        for item in assignments:
            emp = item.employee
            emp_id = getattr(emp, "employee_id", None)
            effective_status = (
                day_attendance.get(emp_id, "Absent")
                if has_recorded_attendance
                else item.employment_status
            )

            record = {
                "employee_id": emp_id,
                "full_name": getattr(emp, "full_name", ""),
                "department": item.department,
                "job_title": item.job_title,
                "employment_status": item.employment_status,
                "attendance_status": day_attendance.get(emp_id),
                "date_hired": item.date_hired.isoformat() if item.date_hired else None,
            }

            if effective_status == "Active" or effective_status == "Present":
                present_staff.append(record)
            else:
                on_leave_staff.append(record)

        total_staff = len(present_staff) + len(on_leave_staff)

        return Response(
            {
                "date": query_date.isoformat(),
                "total_staff": total_staff,
                "present_count": len(present_staff),
                "on_leave_count": len(on_leave_staff),
                "present_staff": present_staff,
                "on_leave_staff": on_leave_staff,
            },
            status=status.HTTP_200_OK,
        )