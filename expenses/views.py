from django.shortcuts import render
from rest_framework import status
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import FuelExpense, GuleSeltapUsage, MealExpense, TokenExpense
from .serializers import (
    FuelExpenseSerializer,
    GuleSeltapUsageSerializer,
    MealExpenseSerializer,
    TokenExpenseSerializer,
)

# Create your views here.
def expenses_view(request):
    return render(request, "expenses/expenses.html")

class FuelExpenseCreateAPIView(APIView):
    def post(self, request):
        serializer = FuelExpenseSerializer(data=request.data)
        if serializer.is_valid():
            obj = serializer.save()
            payload = dict(serializer.data)
            payload["quantity_display"] = obj.quantity_display
            return Response(payload, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class TokenExpenseCreateAPIView(APIView):
    def post(self, request):
        serializer = TokenExpenseSerializer(data=request.data)
        if serializer.is_valid():
            obj = serializer.save()
            payload = dict(serializer.data)
            payload["quantity_display"] = obj.quantity_display
            return Response(payload, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class GuleSeltapUsageCreateAPIView(APIView):
    def post(self, request):
        serializer = GuleSeltapUsageSerializer(data=request.data)
        if serializer.is_valid():
            obj = serializer.save()
            payload = dict(serializer.data)
            payload["quantity_display"] = obj.quantity_display
            return Response(payload, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class MealExpenseCreateAPIView(APIView):
    def post(self, request):
        serializer = MealExpenseSerializer(data=request.data)
        if serializer.is_valid():
            obj = serializer.save()
            payload = dict(serializer.data)
            payload["quantity_display"] = obj.quantity_display
            return Response(payload, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

class ExpenseByDateAPIView(APIView):
    def get(self, request):
        date_str = request.query_params.get("date")
        if date_str:
            target_date = parse_date(date_str)
            if not target_date:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            target_date = timezone.localdate()

        fuel_items = [
            {
                "item": "Fuel",
                "quantity": float(fuel.liters),
                "cost": float(fuel.amount),
            }
            for fuel in FuelExpense.objects.filter(date=target_date)
        ]

        token_items = [
            {
                "item": "Token",
                "quantity": float(token.units),
                "cost": float(token.amount),
            }
            for token in TokenExpense.objects.filter(date=target_date)
        ]

        gule_items = [
            {
                "item": gule.item_type,
                "quantity": gule.quantity,
            }
            for gule in GuleSeltapUsage.objects.filter(date=target_date)
        ]

        meal_items = [
            {
                "item": "Plate" if meal.plates == 1 else "Plates",
                "quantity": meal.plates,
            }
            for meal in MealExpense.objects.filter(date=target_date)
        ]

        return Response({
            "date": target_date.isoformat(),
            "fuel": fuel_items,
            "token": token_items,
            "gule_seltap": gule_items,
            "meals": meal_items,
        })