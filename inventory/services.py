import logging

from django.db import transaction
from django.db.models import Sum

from .models import UngaBale

logger = logging.getLogger(__name__)


def get_available_bales():
    total = UngaBale.objects.aggregate(total=Sum("number_of_bales"))["total"]
    return int(total or 0)


def get_available_bales_by_size(target_size):
    normalized_target = str(target_size or "").strip().upper().replace(" ", "")
    if normalized_target in ("1KG", "1KGS"):
        target = "1KG"
    elif normalized_target in ("2KG", "2KGS"):
        target = "2KG"
    else:
        return 0

    total = 0
    for bale in UngaBale.objects.only("number_of_bales", "packets_kg"):
        cleaned = str(bale.packets_kg or "").strip().upper().replace(" ", "")
        matches = (
            (target == "1KG" and (cleaned in ("1KG", "1KGS") or "1KG" in cleaned))
            or (target == "2KG" and (cleaned in ("2KG", "2KGS") or "2KG" in cleaned))
        )
        if matches:
            total += int(bale.number_of_bales or 0)
    return total


def reduce_stock(bales_count):
    try:
        bales_to_reduce = int(bales_count)
        if bales_to_reduce <= 0:
            return False

        with transaction.atomic():
            rows = list(UngaBale.objects.select_for_update().order_by("id"))
            total = sum(int(row.number_of_bales or 0) for row in rows)
            if total < bales_to_reduce:
                return False

            remaining = bales_to_reduce
            for row in rows:
                if remaining <= 0:
                    break
                current = int(row.number_of_bales or 0)
                if current <= 0:
                    continue
                deduct = min(current, remaining)
                row.number_of_bales = current - deduct
                row.save(update_fields=["number_of_bales"])
                remaining -= deduct

            return remaining == 0
    except Exception as exc:
        logger.error("Error reducing bale stock by %s: %s", bales_count, exc)
        return False