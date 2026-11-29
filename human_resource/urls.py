from django.urls import path
from . import views

app_name = "hr"

urlpatterns = [
    path("", views.humanresource_view, name="index"),
    path("api/personal-information/", views.PersonalInformationAPIView.as_view(), name="api-personal-info"),
    path("api/job-assignment/", views.JobAssignmentAPIView.as_view(), name="api-job-assignment"),
    path("api/job-assignment/<str:employee_id>/", views.JobAssignmentDetailAPIView.as_view(), name="api-job-assignment-detail"),
    path("api/payment-information/", views.PaymentInformationAPIView.as_view(), name="api-payment-info"),
    path("api/payment-information/<str:employee_id>/", views.PaymentInformationDetailAPIView.as_view(), name="api-payment-info-detail"),
    path("api/attendance/", views.AttendanceAPIView.as_view(), name="api-attendance"),
    path("api/summary/", views.EmployeeDateSummaryAPIView.as_view(), name="api-date-summary"),
    path("api/payment-information/", views.PaymentInformationAPIView.as_view(), name="api-payment-info"),
    path("api/payment-information/<str:employee_id>/", views.PaymentInformationDetailAPIView.as_view(), name="api-payment-info-detail"),
    path("api/payments/reset/", views.ResetPaymentsAPIView.as_view(), name="api-payments-reset"),
    path("api/payments/reset/", views.ResetPaymentsAPIView.as_view(), name="api-payments-reset"),
]
