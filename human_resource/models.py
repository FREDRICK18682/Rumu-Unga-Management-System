import secrets
import string
from django.db import models


def generate_employee_id():
    chars = string.ascii_uppercase + string.digits
    code = "".join(secrets.choice(chars) for _ in range(8))
    return f"EMP-{code}"


class PersonalInformation(models.Model):
    GENDER_CHOICES = [
        ("Male", "Male"),
        ("Female", "Female"),
        ("Other", "Other"),
    ]

    employee_id = models.CharField(
        max_length=100,
        primary_key=True,
        default=generate_employee_id,
        editable=False,
    )
    full_name = models.CharField(max_length=500)
    id_number = models.CharField(max_length=11, unique=True)
    phone_number = models.CharField(max_length=10)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES)
    date_of_birth = models.DateField()
    emergency_number = models.CharField(max_length=10)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "personal_information"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.employee_id:
            self.employee_id = generate_employee_id()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee_id} - {self.full_name}"


class JobAssignment(models.Model):
    EMPLOYMENT_TYPE_CHOICES = [
        ("Permanent", "Permanent"),
        ("Contract", "Contract"),
        ("Casual/Daily", "Casual/Daily"),
    ]

    EMPLOYMENT_STATUS_CHOICES = [
        ("Active", "Active"),
        ("On Leave", "On Leave"),
        ("Suspended", "Suspended"),
        ("Terminated", "Terminated"),
    ]

    # References PersonalInformation.employee_id (column in DB is `employee_id`)
    employee = models.ForeignKey(
        PersonalInformation,
        on_delete=models.CASCADE,
        related_name="job_assignments",
    )
    department = models.CharField(max_length=200)
    job_title = models.CharField(max_length=200)
    employment_type = models.CharField(max_length=100, choices=EMPLOYMENT_TYPE_CHOICES)
    date_hired = models.DateField()
    employment_status = models.CharField(
        max_length=100,
        choices=EMPLOYMENT_STATUS_CHOICES,
        default="Active",
    )

    class Meta:
        db_table = "job_assignment"
        ordering = ["-date_hired"]

    def __str__(self):
        return f"{self.employee_id} - {self.employee.full_name} ({self.job_title})"


class PaymentInformation(models.Model):
    PAYMENT_BASIS_CHOICES = [
        ("Monthly", "Monthly"),
        ("Daily", "Daily"),
        ("Per Bale", "Per Bale"),
    ]

    PAYMENT_METHOD_CHOICES = [
        ("Mobile Money (M-Pesa)", "Mobile Money (M-Pesa)"),
        ("Cash", "Cash"),
    ]

    PAYMENT_STATUS_CHOICES = [
        ("Not Yet Paid", "Not Yet Paid"),
        ("Paid", "Paid"),
    ]

    # References PersonalInformation.employee_id (column in DB is `employee_id`)
    employee = models.ForeignKey(
        PersonalInformation,
        on_delete=models.CASCADE,
        related_name="payment_informations",
    )
    payment_basis = models.CharField(max_length=100, choices=PAYMENT_BASIS_CHOICES)
    payment_method = models.CharField(max_length=100, choices=PAYMENT_METHOD_CHOICES)
    mpesa_number = models.CharField(max_length=10, blank=True, null=True)
    kra_pin = models.CharField(max_length=50)
    payment_status = models.CharField(
        max_length=50,
        choices=PAYMENT_STATUS_CHOICES,
        default="Not Yet Paid",
    )
    last_reset_date = models.DateField(blank=True, null=True)
    pay_period_key = models.CharField(max_length=50, blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payment_information"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.employee_id} - {self.employee.full_name} ({self.payment_method})"


class Attendance(models.Model):
    ATTENDANCE_STATUS_CHOICES = [
        ("Present", "Present"),
        ("Absent", "Absent"),
    ]

    employee = models.ForeignKey(
        PersonalInformation,
        on_delete=models.CASCADE,
        related_name="attendances",
    )
    date = models.DateField()
    status = models.CharField(
        max_length=20,
        choices=ATTENDANCE_STATUS_CHOICES,
        default="Present",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "attendance"
        ordering = ["-date", "employee"]
        unique_together = ("employee", "date")

    def __str__(self):
        return f"{self.employee_id} - {self.date} ({self.status})"