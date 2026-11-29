from django.urls import path
from .views import (
    maintenances_view,
    )

app_name = 'maintenances'

urlpatterns = [
    path('', maintenances_view, name='index'),
    ]