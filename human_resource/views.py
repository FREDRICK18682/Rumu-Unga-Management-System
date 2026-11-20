from django.shortcuts import render
from rest_framework import generics
from .models import JobAssignment, PaymentInformation, PersonalInformation
from .serializers import (
    JobAssignmentSerializer,
    PaymentInformationSerializer,
    PersonalInformationSerializer,
)


def humanresource_view(request):
    return render(request, "human_resource/humanresource.html")


# API to create PersonalInformation (auto-generates alphanumeric employee_id)
class PersonalInformationAPIView(generics.ListCreateAPIView):
    queryset = PersonalInformation.objects.all()
    serializer_class = PersonalInformationSerializer


# API to create JobAssignment linked via employee (employee_id)
class JobAssignmentAPIView(generics.ListCreateAPIView):
    queryset = JobAssignment.objects.select_related("employee").all()
    serializer_class = JobAssignmentSerializer


# API to create PaymentInformation linked via employee (employee_id)
class PaymentInformationAPIView(generics.ListCreateAPIView):
    queryset = PaymentInformation.objects.select_related("employee").all()
    serializer_class = PaymentInformationSerializer