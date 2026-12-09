from django.urls import path
from .views import (FinanceProcurementSyncAPIView,
                    FinanceMaintenanceSyncAPIView,
                    FinanceSalesSyncAPIView,
                    FinanceCreditSyncAPIView,
                     finances_view)

app_name = "finances"

urlpatterns = [
    path("", finances_view, name="index"),
    path(
        "api/procurement-items/", 
        FinanceProcurementSyncAPIView.as_view(), 
        name="finance-procurement-items",
        ),
    path(
        "api/maintenance-items/",
        FinanceMaintenanceSyncAPIView.as_view(),
        name="finance-maintenance-items",
    ),
    path(
        "api/sales-items/",
        FinanceSalesSyncAPIView.as_view(),
        name="finance-sales-item",
    ),
    path("api/credit-items/", 
    FinanceCreditSyncAPIView.as_view(),
    name="finance_credit_items"),
]