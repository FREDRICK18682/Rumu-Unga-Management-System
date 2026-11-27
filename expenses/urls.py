from django.urls import path
from . import views
from .views import (
    ExpenseByDateAPIView,
    FuelExpenseCreateAPIView,
    GuleSeltapUsageCreateAPIView,
    MealExpenseCreateAPIView,
    TokenExpenseCreateAPIView,
)

app_name = "expenses"

urlpatterns = [
    path("", views.expenses_view, name="index"),
    path("api/expenses-by-date/", ExpenseByDateAPIView.as_view(), name="expenses-by-date-api"),
    path("api/fuel/", FuelExpenseCreateAPIView.as_view(), name="fuel-create-api"),
    path("api/token/", TokenExpenseCreateAPIView.as_view(), name="token-create-api"),
    path("api/gule-seltap/", GuleSeltapUsageCreateAPIView.as_view(), name="gule-create-api"),
    path("api/meals/", MealExpenseCreateAPIView.as_view(), name="meals-create-api"),
]