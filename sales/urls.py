from django.urls import path
from . import views
from .views import (sale_home, PaidBalesRecordsAPIView, 
                    ProcessSizedBaleSaleAPIView, ProcessBaleSalePaymentAPIView, 
                    ReceiveBaleStockAPIView, SendUnpaidBalesCreditAPIView, 
                    RecordsOfUnpaidBalesAPIView, DailySalesSummeryAPiView,
                    SendSalesToFinancesAPIView, SalesFinanceFeedAPIView)

app_name = 'sale'  

urlpatterns = [
    path('', views.sale_home, name='home'),  
    path('api/paid-bales/', PaidBalesRecordsAPIView.as_view(), name='api-paid-bales'),
    path('api/unpaid-bales/', RecordsOfUnpaidBalesAPIView.as_view(), name='api-unpaid-bales'),
    path('api/daily-summary/', DailySalesSummeryAPiView.as_view(), name='api-daily-summary' ),
    path(
    "api/send-unpaid-bales-credit/",
    SendUnpaidBalesCreditAPIView.as_view(),
    name="api-send-unpaid-bales-credit"),
    path(
        "api/receive-bale-stock/",
        ReceiveBaleStockAPIView.as_view(),
        name="receive_bale_stock",
    ),
    path(
        "api/process-bale-payment/",
        ProcessBaleSalePaymentAPIView.as_view(),
        name="process_bale_payment",
    ),
    path(
        "api/process-sized-sale/",
        ProcessSizedBaleSaleAPIView.as_view(),
        name="process_sized_sale",
    ),
    path("api/send-to-finances/", 
         SendSalesToFinancesAPIView.as_view(), 
         name="api-send-to-finances"),
    path("api/finance-feed/", 
         SalesFinanceFeedAPIView.as_view(), 
         name="finance-feed"),
]