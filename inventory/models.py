from django.db import models, transaction


# to create the table for the unga bales
class UngaBale(models.Model):
    number_of_bales = models.IntegerField(help_text="Total count of bales")
    packets_kg = models.CharField(
        max_length=100,
        help_text="eg, 2kg, 1kg 5kg",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.number_of_bales} bales ({self.packets_kg})"


# to create the table for the company owned machines
class CompanyMachinery(models.Model):
    STATUS_CHOICES = (
        ('Operational', 'Operational'),
        ('Under Maintenance', 'Under Maintenance'),
        ('Damaged', 'Damaged'),
    )
    machinery_name = models.CharField(max_length=350)
    status = models.CharField(
        max_length=100,
        choices=STATUS_CHOICES,
        default="Operational",
    )
    last_serviced = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.machinery_name} - {self.status}"

    def save(self, *args, **kwargs):
        skip_maintenance_handoff = kwargs.pop("skip_maintenance_handoff", False)

        should_handoff = False
        if self.status == "Damaged":
            self.status = "Under Maintenance"
            should_handoff = True

        super().save(*args, **kwargs)

        if should_handoff and not skip_maintenance_handoff:
            from maintenances.models import Maintenance

            with transaction.atomic():
                has_open_job = Maintenance.objects.filter(
                    machine=self,
                    status__in=["pending", "in_progress"],
                ).exists()
                if not has_open_job:
                    Maintenance.objects.create(
                        machine=self,
                        task="Reported damaged in inventory - inspect and repair",
                        technician="Unassigned",
                        status="in_progress",
                    )