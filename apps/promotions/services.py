"""Creating, changing and deleting promo codes (Laravel `PromoCodeController` + `PromoCodeRequest`).

Laravel let any signed-in user attach any product to a promo code and checked no permission at all. Here the screen's
permission is required, and a promo code can only hold products the user may see (a vendor's own).
"""

from datetime import datetime, time
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.catalog.models import Product
from apps.catalog.product_scopes import products_visible_to

from .models import PromoCode, PromoCodeProduct, Recurrence
from .scopes import promo_codes_visible_to

NOT_FOUND = "Promo code not found."
FIELDS = (
    "name",
    "coupon_code",
    "description",
    "type",
    "value",
    "max_value",
    "max_frequency",
    "max_user_frequency",
    "start_date",
    "end_date",
    "recurrence",
    "recurring_days",
    "status",
    "product_ids",
)


class PromoError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def text_field(value, label: str, *, required: bool, limit: int = 255) -> str | None:
    text = "" if value is None else str(value).strip()
    if not text:
        if required:
            raise PromoError(f"The {label} field is required.")
        return None
    if len(text) > limit:
        raise PromoError(f"The {label} may not be greater than {limit} characters.")
    return text


def number_field(value, label: str, *, minimum: Decimal | None = None) -> Decimal | None:
    if value is None or value == "" or str(value).lower() in ("na", "infinite", "indefinitely"):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise PromoError(f"The {label} must be a number.") from None
    if not number.is_finite() or abs(number) >= Decimal(10) ** 10:
        raise PromoError(f"The {label} must be a number.")
    if minimum is not None and number < minimum:
        raise PromoError(f"The {label} must be at least {minimum}.")
    return number.quantize(Decimal("0.01"))


def count_field(value, label: str) -> int | None:
    number = number_field(value, label, minimum=Decimal(1))
    if number is None:
        return None
    if number != number.to_integral_value() or number > 1_000_000_000:
        raise PromoError(f"The {label} must be a whole number.")
    return int(number)


def _moment(value, label: str, *, end_of_day: bool = False) -> datetime | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    parsed = parse_datetime(text)
    if parsed is None:
        day = parse_date(text[:10])
        if day is None:
            raise PromoError(f"The {label} is not a valid date.")
        parsed = datetime.combine(day, time.max.replace(microsecond=0) if end_of_day else time.min)
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


def _recurrence(raw, days_raw) -> tuple[str | None, int | None]:
    title = text_field(raw, "recurrence", required=False)
    if title is None:
        return None, None
    found = next((r for r in Recurrence.objects.all() if r.title.strip().lower() == title.lower()), None)
    if found is None:
        raise PromoError("The selected recurrence is invalid.")
    if found.title.strip().lower() == "daily":
        return found.title, None  # it runs every day, so there is no window to choose
    days = count_field(days_raw, "recurring days")
    if days is not None and days > found.days:
        raise PromoError(f"The recurring days cannot be more than {found.days} for {found.title}.")
    return found.title, days


def product_ids_for(raw, user) -> list[int]:
    """Product ids the user may use. A product that has been deleted since is dropped, one of someone else's refused."""
    if not isinstance(raw, list):
        raise PromoError("The product ids field is required.")
    ids: list[int] = []
    for item in raw:
        if isinstance(item, dict):
            item = item.get("product_id", item.get("id"))
        if isinstance(item, bool) or not str(item).strip().lstrip("-").isdigit():
            raise PromoError("The product ids must be whole numbers.")
        if int(item) not in ids:
            ids.append(int(item))
    existing = set(Product.objects.filter(pk__in=ids, is_deleted=False).values_list("pk", flat=True))
    allowed = set(Product.objects.filter(products_visible_to(user), pk__in=existing).values_list("pk", flat=True))
    if existing - allowed:
        raise PromoError("You can only use your own products in a promo code.")
    kept = [i for i in ids if i in allowed]
    if not kept:
        raise PromoError("Select at least one product.")
    return kept


def clean(data: dict, user, *, current: PromoCode | None = None) -> dict:
    """The checked values to store. `data` holds what the form sent; on an update, what it left out keeps its value."""
    if current is not None:
        current_ids = list(PromoCodeProduct.objects.filter(promo_code=current).values_list("product_id", flat=True))
        base = {
            "name": current.name,
            "coupon_code": current.coupon_code,
            "description": current.description,
            "type": current.type,
            "value": current.value,
            "max_value": current.max_value,
            "max_frequency": current.max_frequency,
            "max_user_frequency": current.max_user_frequency,
            "start_date": current.start_date,
            "end_date": current.end_date,
            "recurrence": current.recurrence,
            "recurring_days": current.recurring_days,
            "status": current.status,
            "product_ids": current_ids,
        }
        data = {**base, **{k: data[k] for k in FIELDS if k in data}}

    name = text_field(data.get("name"), "name", required=True)
    code = text_field(data.get("coupon_code"), "coupon code", required=True)
    if PromoCode.objects.filter(coupon_code__iexact=code).exclude(pk=current.pk if current else None).exists():
        raise PromoError("The coupon code has already been taken.")
    kind = str(data.get("type") or "").strip().lower()
    kind = "fixed" if kind == "fix" else kind
    if kind not in ("fixed", "percentage"):
        raise PromoError("The selected type is invalid.")
    value = number_field(data.get("value"), "value", minimum=Decimal("0.01"))
    if value is None:
        raise PromoError("The value field is required.")
    if kind == "percentage" and value > 100:
        raise PromoError("A percentage cannot be more than 100.")
    cap = number_field(data.get("max_value"), "max amount", minimum=Decimal(1)) if kind == "percentage" else None
    start = _moment(data.get("start_date"), "start date")
    end = _moment(data.get("end_date"), "end date", end_of_day=True)
    if start and end and end.date() < start.date():
        raise PromoError("The end date must be a date after or equal to the start date.")
    recurrence, days = _recurrence(data.get("recurrence"), data.get("recurring_days"))
    status = data.get("status")
    if isinstance(status, str):
        status = status.strip().lower() in ("1", "true", "active")
    return {
        "name": name,
        "coupon_code": code,
        "description": text_field(data.get("description"), "description", required=False, limit=5000),
        "type": kind,
        "value": value,
        "max_value": cap,
        "max_frequency": count_field(data.get("max_frequency"), "max frequency"),
        "max_user_frequency": count_field(data.get("max_user_frequency"), "max frequency per user"),
        "start_date": start,
        "end_date": end,
        "recurrence": recurrence,
        "recurring_days": days,
        "status": bool(status),
        "product_ids": product_ids_for(data.get("product_ids"), user),
    }


@transaction.atomic
def create_promo_code(*, user, country_id: int, language_id: int, data: dict) -> PromoCode:
    values = clean(data, user)
    product_ids = values.pop("product_ids")
    now = timezone.now()
    promo = PromoCode.objects.create(
        user=user,
        country_id=country_id,
        language_id=language_id,
        product_ids=product_ids,
        created_at=now,
        updated_at=now,
        **values,
    )
    PromoCodeProduct.objects.bulk_create([PromoCodeProduct(promo_code=promo, product_id=p) for p in product_ids])
    return promo


@transaction.atomic
def update_promo_code(*, user, promo_id: int, data: dict) -> PromoCode | None:
    promo = promo_codes_visible_to(user).select_for_update().filter(pk=promo_id).first()
    if promo is None:
        return None
    values = clean(data, user, current=promo)
    product_ids = values.pop("product_ids")
    for field, value in values.items():
        setattr(promo, field, value)
    promo.product_ids = product_ids
    promo.updated_at = timezone.now()
    promo.save()
    PromoCodeProduct.objects.filter(promo_code=promo).delete()
    PromoCodeProduct.objects.bulk_create([PromoCodeProduct(promo_code=promo, product_id=p) for p in product_ids])
    return promo


@transaction.atomic
def delete_promo_code(*, user, promo_id: int) -> bool:
    promo = promo_codes_visible_to(user).filter(pk=promo_id).first()
    if promo is None:
        return False
    promo.delete()  # its product links go with it
    return True


__all__ = ["PromoError", "NOT_FOUND", "create_promo_code", "update_promo_code", "delete_promo_code"]
