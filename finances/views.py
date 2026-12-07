from django.shortcuts import render

# Create your views here.


def finances_view(request):
    return render(request, "finances/finances.html")