"""Creating, changing and deleting recurring promos (Laravel `RecurringPromoController`).

Laravel listed every vendor's recurring promos to every signed-in user, yet let only the creator open, change or delete
one (so an admin could not manage them). Here an admin or sub admin sees and manages all, anyone else only their own,
and a vendor can only use their own products. The old form sent "fix" for a fixed amount while the server accepted only
"amount", so a fixed discount could never be saved; both are accepted now and stored as "amount".
"""

import json
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.catalog.models import Product

from .models import Recurrence, RecurringPromo
from .recurring import ids_in
from .recurring_scopes import recurring_promos_visible_to
from .services import PromoError, number_field, product_ids_for, text_field

NOT_FOUND = "Recurring promo not found."
FIELDS = ("name", "start_date", "value", "type", "firstvalue", "firsttype", "recurrence", "status", "product_ids")


def _kind(raw, label: str) -> str:
    kind = str(raw or "").strip().lower()
    kind = {"fix": "amount", "fixed": "amount", "percent": "percentage"}.get(kind, kind)
    if kind not in ("percentage", "amount"):
        raise PromoError(f"The selected {label} is invalid.")
    return kind


def _discount(raw, kind: str, label: str) -> Decimal:
    value = number_field(raw, label, minimum=Decimal(0))
    if value is None:
        raise PromoError(f"The {label} field is required.")
    if kind == "percentage" and value > 100:
        raise PromoError("A percentage cannot be more than 100.")
    return value


def _recurrence_ids(raw) -> str:
    """The stored text: the ids of the chosen recurrences that exist ("all" chooses every one)."""
    if isinstance(raw, list) and "all" in raw or raw == "all":
        wanted = list(Recurrence.objects.values_list("pk", flat=True))
    else:
        wanted = ids_in(raw)
    known = set(Recurrence.objects.filter(pk__in=wanted).values_list("pk", flat=True))
    kept = [i for i in wanted if i in known]
    if not kept:
        raise PromoError("Select at least one recurrence.")
    return ",".join(str(i) for i in kept)


def _start(raw) -> date:
    text = str(raw or "").strip()
    day = parse_date(text[:10]) if text else None
    if day is None:
        raise PromoError("The start date field is required." if not text else "The start date is not a valid date.")
    return day


def _grouped(product_ids: list[int]) -> str:
    """{"store id": [product ids]}, the store read from each product (never taken from the browser)."""
    out: dict[str, list[int]] = {}
    for pk, store_id in Product.objects.filter(pk__in=product_ids).order_by("pk").values_list("pk", "store_id"):
        out.setdefault(str(store_id), []).append(pk)
    return json.dumps(out)


def clean(data: dict, user, *, current: RecurringPromo | None = None) -> dict:
    if current is not None:
        from .recurring_selectors import product_ids_of

        base = {
            "name": current.name,
            "start_date": current.start_date,
            "value": current.value,
            "type": current.type,
            "firstvalue": current.firstvalue,
            "firsttype": current.firsttype,
            "recurrence": current.recurrence,
            "status": current.status,
            "product_ids": product_ids_of(current),
        }
        data = {**base, **{k: data[k] for k in FIELDS if k in data}}
    kind = _kind(data.get("type"), "recurring purchase type")
    first_kind = _kind(data.get("firsttype"), "starting recurring purchase type")
    status = data.get("status")
    if isinstance(status, str):
        status = status.strip().lower() in ("1", "true", "active")
    ids = product_ids_for(data.get("product_ids"), user)
    return {
        "name": text_field(data.get("name"), "name", required=True),
        "start_date": _start(data.get("start_date")),
        "type": kind,
        "value": _discount(data.get("value"), kind, "value"),
        "firsttype": first_kind,
        "firstvalue": _discount(data.get("firstvalue"), first_kind, "starting value"),
        "recurrence": _recurrence_ids(data.get("recurrence")),
        "status": "active" if status else "inactive",
        "product_json": _grouped(ids),
    }


def create_recurring_promo(*, user, data: dict) -> RecurringPromo:
    values = clean(data, user)
    now = timezone.now()
    return RecurringPromo.objects.create(user=user, created_at=now, updated_at=now, **values)


@transaction.atomic
def update_recurring_promo(*, user, promo_id: int, data: dict) -> RecurringPromo | None:
    promo = recurring_promos_visible_to(user).select_for_update().filter(pk=promo_id).first()
    if promo is None:
        return None
    for field, value in clean(data, user, current=promo).items():
        setattr(promo, field, value)
    promo.updated_at = timezone.now()
    promo.save()
    return promo


def delete_recurring_promo(*, user, promo_id: int) -> bool:
    promo = recurring_promos_visible_to(user).filter(pk=promo_id).first()
    if promo is None:
        return False
    promo.delete()
    return True
