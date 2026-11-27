from rest_framework import serializers
from .models import FuelExpense, TokenExpense, GuleSeltapUsage, MealExpense


class FuelExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = FuelExpense
        fields = "__all__"


class TokenExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = TokenExpense
        fields = "__all__"


class GuleSeltapUsageSerializer(serializers.ModelSerializer):
    class Meta:
        model = GuleSeltapUsage
        fields = "__all__"


class MealExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = MealExpense
        fields = "__all__"