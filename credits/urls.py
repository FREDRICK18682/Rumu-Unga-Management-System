from django.urls import path
from .views import (credits_view, 
ReceiveCreditAPIView, 
ClearCreditAPIView, 
ClearedCreditListAPIView,
SendCreditToFinanceAPIView, 
CreditListAPIView)

app_name = 'credits'

urlpatterns = [
    path('', credits_view, name='index'),
    path("api/credits/ingest/", ReceiveCreditAPIView.as_view(), name="receive-credit"),
    path("api/credits/", CreditListAPIView.as_view(), name="credit-list"),
    path("api/credits/<int:pk>/pay/", ClearCreditAPIView.as_view(), name="api-credit-pay"),
    path("api/cleared/", 
    ClearedCreditListAPIView.as_view(), 
    name="cleared-credit-list"),
    path("api/send-to-finance/", 
    SendCreditToFinanceAPIView.as_view(), 
    name="send_credit_to_finance"),
]