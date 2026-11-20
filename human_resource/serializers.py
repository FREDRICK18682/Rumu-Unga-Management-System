from rest_framework import serializers
from .models import JobAssignment, PaymentInformation, PersonalInformation


class JobAssignmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobAssignment
        fields = "__all__"


class PaymentInformationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentInformation
        fields = "__all__"


class PersonalInformationSerializer(serializers.ModelSerializer):
    job_assignment = serializers.SerializerMethodField()
    payment_information = serializers.SerializerMethodField()

    class Meta:
        model = PersonalInformation
        fields = "__all__"
        read_only_fields = ["employee_id", "created_at"]

    def get_job_assignment(self, obj):
        job = obj.job_assignments.first()
        return JobAssignmentSerializer(job).data if job else None

    def get_payment_information(self, obj):
        pay = obj.payment_informations.first()
        return PaymentInformationSerializer(pay).data if pay else None