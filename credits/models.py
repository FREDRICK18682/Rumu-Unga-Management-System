from django.db import models
from django.utils import timezone
from decimal import Decimal

# Create your models here.

class Credit(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        PARTIAL = "partial", "Partial"
        CLEARED = "cleared", "Cleared"

    external_id = models.CharField(max_length=120, unique=True, null=True, blank=True)
    source = models.CharField(max_length=120)
    source_type = models.CharField(max_length=30, blank=True)  # "local" or "school"
    kgs = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    unga_grade = models.CharField(max_length=50, null=True, blank=True)
    date = models.DateField(null=True, blank=True)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    balance = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )

    def save(self, *args, **kwargs):
        original = Decimal(str(self.original_amount or "0.00"))
        paid = Decimal(str(self.paid_amount or "0.00"))
        self.balance = max(Decimal("0.00"), (original - paid).quantize(Decimal("0.01")))

        if self.balance <= Decimal("0.00"):
            self.status = self.Status.CLEARED
        elif paid > Decimal("0.00"):
            self.status = self.Status.PARTIAL
        else:
            self.status = self.Status.OPEN

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.source} - Balance: {self.balance}"


class ClearedCredit(models.Model):
    credit = models.ForeignKey(
        Credit,
        on_delete=models.RESTRICT,
        related_name="cleared_credits",
        null=True,
        blank=True,
    )
    sources = models.CharField(max_length=120)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2)
    remain_amount = models.DecimalField(max_digits=12, decimal_places=2)
    date = models.DateField(default=timezone.localdate)

    def __str__(self):
        return f"{self.sources} - Paid {self.paid_amount} on {self.date}"