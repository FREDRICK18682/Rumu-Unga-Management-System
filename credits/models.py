from django.db import models
from django.utils import timezone

# Create your models here.


class Credit(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        PARTIAL = "partial", "Partial"
        CLEARED = "cleared", "Cleared"

    source = models.CharField(max_length=120)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    balance = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )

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