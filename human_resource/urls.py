from django.urls import path
from . import views

app_name = "hr"

urlpatterns = [
    path("", views.humanresource_view, name="index"),
    path("api/personal-information/", views.PersonalInformationAPIView.as_view(), name="api-personal-info"),
    path("api/job-assignment/", views.JobAssignmentAPIView.as_view(), name="api-job-assignment"),
    path("api/payment-information/", views.PaymentInformationAPIView.as_view(), name="api-payment-info"),
]