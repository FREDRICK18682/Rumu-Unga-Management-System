from django.db import models, transaction
from django.utils import timezone
from inventory.models import CompanyMachinery


class Maintenance(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
    ]

    MAINTENANCE_TYPE_CHOICES = [
        ("Service", "Service"),
        ("Repair", "Repair"),
    ]

    machine = models.ForeignKey(
        CompanyMachinery,
        on_delete=models.CASCADE,
        related_name="maintenance_records",
    )
    task = models.CharField(max_length=255)
    maintenance_type = models.CharField(
        max_length=20,
        choices=MAINTENANCE_TYPE_CHOICES,
        blank=True,
        default="",
    )
    date_filed = models.DateField(null=True, blank=True)
    repaired_part = models.CharField(max_length=255, blank=True, default="")
    completion_date = models.DateField(null=True, blank=True)
    labour_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    part_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    technician = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="in_progress",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.machine.machinery_name} - {self.get_status_display()}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        with transaction.atomic():
            machine = CompanyMachinery.objects.select_for_update().get(pk=self.machine_id)

            if self.status == "completed":
                has_other_open = (
                    Maintenance.objects.filter(
                        machine=machine,
                        status__in=["pending", "in_progress"],
                    )
                    .exclude(pk=self.pk)
                    .exists()
                )
                if not has_other_open:
                    machine.status = "Operational"
                    machine.last_serviced = self.completion_date or timezone.localdate()
                    machine.save(
                        update_fields=["status", "last_serviced"],
                        skip_maintenance_handoff=True,
                    )
            elif self.status in ("pending", "in_progress"):
                if machine.status != "Under Maintenance":
                    machine.status = "Under Maintenance"
                    machine.save(
                        update_fields=["status"],
                        skip_maintenance_handoff=True,
                    )