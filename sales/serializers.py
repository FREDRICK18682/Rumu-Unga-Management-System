from rest_framework import serializers
from .models import PaidBalesRecords, RecordsOfUnpaidBales

class PaidBalesRecordsSerializer(serializers.ModelSerializer):
    money_collected = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True
    )
    class Meta:
        model = PaidBalesRecords
        fields="__all__"


class RecordsOfUnpaidBalesSerializer(serializers.ModelSerializer):
    total_value = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True
    )
    class Meta:
        model = RecordsOfUnpaidBales
        fields="__all__"
#serilaizer for the APi to display the record for a given date
class DailySalesSummerySerializer(serializers.Serializer):
    data = serializers.DateField()
    paid_sales = PaidBalesRecordsSerializer()
    unpaid_sales = RecordsOfUnpaidBalesSerializer()