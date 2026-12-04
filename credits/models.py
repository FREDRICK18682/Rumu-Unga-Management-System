from decimal import Decimal
from django.db import models
from django.utils import timezone


class Credit(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        PARTIAL = "partial", "Partial"
        CLEARED = "cleared", "Cleared"

    external_id = models.CharField(max_length=120, unique=True, null=True, blank=True)
    customer_name = models.CharField(max_length=120, blank=True, default="")
    phone_number = models.CharField(max_length=25, blank=True, default="")
    source = models.CharField(max_length=120)
    source_type = models.CharField(max_length=30, blank=True)  # "local", "school", or "bales"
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
        customer_label = f"{self.customer_name} - " if self.customer_name else ""
        return f"{customer_label}{self.source} - Balance: {self.balance}"


class ClearedCredit(models.Model):
    credit = models.ForeignKey(
        Credit,
        on_delete=models.RESTRICT,
        related_name="cleared_credits",
        null=True,
        blank=True,
    )
    customer_name = models.CharField(max_length=120, blank=True, default="")
    phone_number = models.CharField(max_length=25, blank=True, default="")
    sources = models.CharField(max_length=120)
    original_amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2)
    remain_amount = models.DecimalField(max_digits=12, decimal_places=2)
    date = models.DateField(default=timezone.localdate)

    def save(self, *args, **kwargs):
        if self.credit_id:
            if not self.customer_name:
                self.customer_name = self.credit.customer_name or ""
            if not self.phone_number:
                self.phone_number = self.credit.phone_number or ""
        super().save(*args, **kwargs)

    def __str__(self):
        customer_label = f"{self.customer_name} - " if self.customer_name else ""
        return f"{customer_label}{self.sources} - Paid {self.paid_amount} on {self.date}"    