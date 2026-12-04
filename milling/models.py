from django.db import models
from django.utils import timezone


class PaymentStatus(models.TextChoices):
    PAID = "Paid", "Paid"
    CREDIT = "Credit", "Credit"


# Create your models here.
class LocalMilling(models.Model):
    customer_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Name of the customer (required when on credit)",
    )
    phone_number = models.CharField(
        max_length=25,
        blank=True,
        default="",
        help_text="Phone number of the customer (required when on credit)",
    )
    kgs = models.CharField(
        max_length=50,
        help_text="eg, 1kgs, 5kgs, 9kgs",
    )
    unga_grade = models.CharField(
        max_length=50,
        help_text="grade 1, grade 2",
    )
    total_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="The cost of money collected",
    )
    payment_status = models.CharField(
        max_length=10,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PAID,
        help_text="Whether the milling was Paid or on Credit",
    )
    date_milled = models.DateField(default=timezone.now)

    def __str__(self):
        label = f"{self.customer_name} - " if self.customer_name else ""
        return f"{label}{self.kgs} ({self.unga_grade}) - {self.payment_status}"


class SchoolMillRecords(models.Model):
    name_of_school = models.CharField(
        max_length=500,
        help_text="Name of the school",
    )
    phone_number = models.CharField(
        max_length=25,
        blank=True,
        default="",
        help_text="Phone number for the school (required when on credit)",
    )
    number_of_bags = models.PositiveIntegerField(
        help_text="The number of bags milled for the school",
    )
    total_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="the value of the money collceted",
    )
    payment_status = models.CharField(
        max_length=10,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PAID,
        help_text="Whether the school milling was Paid or on Credit",
    )
    date_milled = models.DateField(default=timezone.now)

    def __str__(self):
        return f"{self.name_of_school} - {self.number_of_bags} bags ({self.payment_status})"