from django.urls import path
from .views import credits_view, ReceiveCreditAPIView, CreditListAPIView

app_name = 'credits'

urlpatterns = [
    path('', credits_view, name='index'),
    path("api/credits/ingest/", ReceiveCreditAPIView.as_view(), name="receive-credit"),
    path("api/credits/", CreditListAPIView.as_view(), name="credit-list"),
]