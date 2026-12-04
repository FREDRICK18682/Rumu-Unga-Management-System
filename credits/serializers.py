from rest_framework import serializers
from  .models import Credit, ClearedCredit

class CreditSerializer(serializers.ModelSerializer):
    class Meta:
        model = Credit
        fields = "__all__"

class ClearedCreditSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClearedCredit
        fields = "__all__"
