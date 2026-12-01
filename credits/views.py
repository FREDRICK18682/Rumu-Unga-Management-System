from django.shortcuts import render

# Create your views here.
def credits_view(request):
    return render(request, 'credits/credits.html')