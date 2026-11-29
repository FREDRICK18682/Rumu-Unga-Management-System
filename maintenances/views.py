from django.shortcuts import render

# Create your views here.

def maintenances_view(request):
    return render(request, 'maintenances/maintenances.html')
