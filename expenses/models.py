from django.db import models
from django.utils import timezone
# Create your models here.

class FuelExpense(models.Model):
    date = models.DateField(default=timezone.localdate)
    driver_name = models.CharField(max_length=120)
    station_name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    liters = models.DecimalField(max_digits=8, decimal_places=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def quantity_display(self) -> str:
        return f"{self.liters:g} Liters"

    def __str__(self) -> str:
        return f"Fuel ({self.date}) - {self.quantity_display}"


class TokenExpense(models.Model):
    date = models.DateField(default=timezone.localdate)
    employee_name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    units = models.DecimalField(max_digits=8, decimal_places=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def quantity_display(self) -> str:
        return f"{self.units:g} Units"

    def __str__(self) -> str:
        return f"Token ({self.date}) - {self.quantity_display}"


class GuleSeltapUsage(models.Model):
    class ItemType(models.TextChoices):
        BUTTERS = "Butters", "Butters"
        SELTAPS = "Seltaps", "Seltaps"

    date = models.DateField(default=timezone.localdate)
    item_type = models.CharField(max_length=20, choices=ItemType.choices)
    quantity = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def quantity_display(self) -> str:
        return f"{self.quantity} {self.item_type}"

    def __str__(self) -> str:
        return f"Gule/Seltap ({self.date}) - {self.quantity_display}"


class MealExpense(models.Model):
    date = models.DateField(default=timezone.localdate)
    plates = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def quantity_display(self) -> str:
        unit = "Plate" if self.plates == 1 else "Plates"
        return f"{self.plates} {unit}"

    def __str__(self) -> str:
        return f"Meals ({self.date}) - {self.quantity_display}"