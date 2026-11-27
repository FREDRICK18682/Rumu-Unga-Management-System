from django.shortcuts import render

# Create your views here.
def expenses_view(request):
    return render(request, "expenses/expenses.html")