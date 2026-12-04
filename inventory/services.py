from django.db import transaction
from django.db.models import Sum
from .models import UngaBale


def get_available_bales():
    total = UngaBale.objects.aggregate(total=Sum("number_of_bales"))["total"]
    return int(total or 0)


def reduce_stock(bales_count):
    try:
        bales_to_reduce = int(bales_count)
        if bales_to_reduce <= 0:
            return False

        with transaction.atomic():
            total = get_available_bales()
            if total < bales_to_reduce:
                return False

            remaining = bales_to_reduce
            for inventory in UngaBale.objects.select_for_update().order_by("id"):
                if remaining <= 0:
                    break
                current = int(inventory.number_of_bales or 0)
                if current <= 0:
                    continue
                deduct = min(current, remaining)
                inventory.number_of_bales = current - deduct
                inventory.save(update_fields=["number_of_bales"])
                remaining -= deduct

            return remaining == 0
    except Exception as e:
        print(f"Error reducing bale stock: {e}")
        return False