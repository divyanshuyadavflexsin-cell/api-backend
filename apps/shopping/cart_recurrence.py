"""The "membership" (recurring) choices the cart page sends with `get-cart`, checked against the real offers.

Laravel took the discount VALUES from the request (`first_order_value`, `recurring_value`...): a browser could say "100
percent" and the cart page, and anything built on that number, showed the goods free. Here the page only names the offer
(`recurring_promo_id`); the type and size of the discount come from the active offer in the database, and only for a
product that offer really lists. Anything else is treated as "no membership for this product".
"""

import json
from itertools import islice

from apps.common.storefront import ascii_int, body, clean_text, value
from apps.promotions.models import RecurringPromo
from apps.promotions.recurring_selectors import product_ids_in

MAX_DETAILS = 100


def _truthy(raw, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return bool(raw)


def _details(raw) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return []
    if not isinstance(raw, list):
        return []
    return [d for d in islice(raw, MAX_DETAILS) if isinstance(d, dict)]


def read(request) -> dict[int, dict]:
    """{product_id: offer} for the products the shopper ticked a membership on, with the offer's real numbers."""
    data = body(request)
    requested = _truthy(data.get("is_recurrence", data.get("is_recurring")))
    if not requested:
        return {}
    wanted: dict[int, dict] = {}
    for detail in _details(data.get("recurrence_details", data.get("recurring_details"))):
        product_id = ascii_int(detail.get("product_id"))
        promo_id = ascii_int(detail.get("recurring_promo_id"))
        if not product_id or not promo_id or not _truthy(detail.get("is_recurrence", detail.get("is_recurring")), True):
            continue
        wanted[product_id] = detail
    if not wanted:
        return {}
    promos = {
        p.pk: p
        for p in RecurringPromo.objects.filter(
            pk__in={ascii_int(d.get("recurring_promo_id")) for d in wanted.values()}, status="active"
        )
    }
    listed = {pk: product_ids_in(p.product_json) for pk, p in promos.items()}
    out: dict[int, dict] = {}
    for product_id, detail in wanted.items():
        promo_id = ascii_int(detail.get("recurring_promo_id"))
        promo = promos.get(promo_id)
        if promo is None or product_id not in listed[promo_id]:
            continue
        days = ascii_int(detail.get("recurrence_days"))
        out[product_id] = {
            "product_id": product_id,
            "is_recurrence": True,
            "recurring_promo_id": promo.pk,
            "recurrence_id": ascii_int(detail.get("recurrence_id")),
            "recurrence_title": clean_text(str(detail.get("recurrence_title") or ""))[:100],
            "recurrence_days": days,
            "start_date": clean_text(str(detail.get("start_date") or ""))[:20] or None,
            "first_order_value": float(promo.firstvalue),
            "first_order_type": promo.firsttype,
            "recurring_value": float(promo.value),
            "recurring_type": promo.type,
        }
    return out


def wants_saved(request) -> bool:
    return ascii_int(value(request, "save_for_later")) == 1
