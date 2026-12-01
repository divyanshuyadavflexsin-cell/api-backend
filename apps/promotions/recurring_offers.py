"""Recurring ("membership") offers shown on a product page: `POST recurring-promos/by-products`."""

import json
from datetime import date, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.common.storefront import ascii_int

from .models import Recurrence, RecurringPromo

DATES_SHOWN = 12
DEFAULT_INTERVAL_DAYS = 7
_SKIP_KEYS = {"store_id", "store_name", "product_name", "product_sku", "id"}


def product_ids_in(raw: str | None) -> set[int]:
    """Every product id mentioned in a promo's `product_json` (a list of ids, or a list of objects with product_id)."""
    try:
        node = json.loads(raw) if raw else None
    except (ValueError, RecursionError):
        return set()
    found: set[int] = set()

    def walk(item, depth=0):
        if depth > 12:
            return
        if isinstance(item, dict):
            number = item.get("product_id")
            if ascii_int(number) is not None:
                found.add(ascii_int(number))
            for key, child in item.items():
                if key not in _SKIP_KEYS:
                    walk(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                walk(child, depth + 1)
        elif isinstance(item, bool):
            return
        elif isinstance(item, int | str) and ascii_int(item) is not None:
            found.add(ascii_int(item))

    walk(node)
    return found


def _recurrences(promo: RecurringPromo) -> list[dict]:
    ids = [n for n in (ascii_int(i) for i in str(promo.recurrence or "").split(",")) if n is not None]
    rows = Recurrence.objects.filter(pk__in=ids).order_by("id")
    return [{"id": r.pk, "title": r.title, "days": r.days} for r in rows]


def _dates(promo: RecurringPromo, recurrences: list[dict]) -> list[str]:
    """The next 12 delivery dates: from the start date, every `days` (the shortest recurrence), none in the past."""
    if not promo.start_date:
        return []
    days = min((r["days"] for r in recurrences if r["days"]), default=DEFAULT_INTERVAL_DAYS)
    current, today = promo.start_date, timezone.now().date()
    days = max(1, int(days))
    if current < today:  # jump straight to the first date that is not past
        current += timedelta(days=((today - current).days + days - 1) // days * days)
    try:
        return [(current + timedelta(days=days * i)).isoformat() for i in range(DATES_SHOWN)]
    except OverflowError:  # a start date or interval so far away that the calendar ends
        return []


def offers_for(product_ids: list[int], vendor_ids: list[int]) -> list[dict]:
    """Active promos that list at least one of the products, merged when they make the same offer."""
    wanted = Q(user_id__in=vendor_ids) if vendor_ids else Q(pk__in=[])
    for pid in product_ids:
        wanted |= Q(product_json__contains=str(pid))
    promos = RecurringPromo.objects.filter(status="active").filter(wanted).order_by("-created_at", "-id")

    offers: dict[str, dict] = {}
    for promo in promos:
        listed = product_ids_in(promo.product_json)  # read once per promo, not once per requested product
        matched = [pid for pid in product_ids if pid in listed]
        if not matched:
            continue
        start: date | None = promo.start_date
        key = "|".join(
            [
                str(promo.firstvalue),
                promo.firsttype,
                str(promo.value),
                promo.type,
                promo.recurrence,
                start.isoformat() if start else "",
            ]
        )
        if key in offers:
            offers[key]["product_ids"] = list(dict.fromkeys([*offers[key]["product_ids"], *matched]))
            continue
        recurrences = _recurrences(promo)
        offers[key] = {
            "id": promo.pk,
            "name": promo.name,
            "product_ids": matched,
            "start_date": start.isoformat() if start else None,
            "offer": {
                "first_order": {"value": promo.firstvalue, "type": promo.firsttype},
                "recurring": {"value": promo.value, "type": promo.type},
            },
            "recurrence": recurrences,
            "dates": _dates(promo, recurrences),
        }
    return list(offers.values())
