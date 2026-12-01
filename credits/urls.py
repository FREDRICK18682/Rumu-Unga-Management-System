from django.urls import path
from .views import credits_view

app_name = 'credits'

urlpatterns = [
    path('', credits_view, name='index'),
]