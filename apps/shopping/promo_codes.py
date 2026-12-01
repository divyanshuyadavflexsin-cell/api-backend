"""Promo codes at the checkout (Laravel `apply_promo_code`, and the `promo_code` of `payment/place_order`).

What Laravel did wrong, and what is different here:
- Pressing "apply" used a use up: it lowered the code's remaining count, for every language row and (through a
  misplaced `orWhere`) for the Spanish row of every other code. Here applying only CHECKS; the code is used up when an
  order is really placed, in the same transaction, and never below zero.
- `place_order` looked a code up by its text alone: an expired or used-up code still gave its discount. Here the same
  checks run again when the order is placed.
- "unlimited" codes crashed (an undefined variable) and the 12-hour clock (`h:i:s`) made the date check wrong in the
  afternoon. A code with no start or end date is treated as expired, as it effectively was.
- Deleted codes do not work. The discount can never be larger than the amount it is taken from.
"""

from django.db import transaction
from django.utils import timezone

from apps.common.storefront import clean_text
from apps.promotions.models import Coupon, CouponDescription

FIXED = {"fix", "reparar"}
MAX_CODE = 100


class PromoError(Exception):
    """A refusal with an English message (translated by the view)."""


def _remaining(raw) -> int | None:
    """None for "unlimited", else how many uses are left (anything unreadable counts as none)."""
    text = str(raw or "").strip().lower()
    if text == "unlimited":
        return None
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else 0


def find(code: str, *, language_id: int, country_id: int, for_update: bool = False) -> CouponDescription | None:
    text = clean_text(str(code or "")).strip()
    if not text or len(text) > MAX_CODE:
        return None
    rows = CouponDescription.objects.select_related("coupon").filter(
        coupon_code__iexact=text,
        language_id=language_id,
        is_deleted=False,
        coupon__country_id=country_id,
        coupon__is_deleted=False,
    )
    if for_update:
        rows = rows.select_for_update(of=("self",))
    return rows.order_by("id").first()


def check(description: CouponDescription) -> Coupon:
    """The coupon, if it may be used right now."""
    coupon = description.coupon
    now = timezone.now()
    if coupon.start_date is None or coupon.end_date is None or not coupon.start_date < now < coupon.end_date:
        raise PromoError("Promo code has been expired.")
    left = _remaining(description.recurrence)
    if left is not None and left <= 0:
        raise PromoError("You can not use this promo code.")
    return coupon


def amount_off(description: CouponDescription, coupon: Coupon, total: float) -> float:
    """What the code takes off `total` (the cart after its own discounts), never more than `total`."""
    if (description.type or "").strip().lower() in FIXED:
        off = float(coupon.value or 0)
    else:
        off = total * float(coupon.value or 0) / 100
    return max(0.0, min(off, max(total, 0.0)))


def use_up(code: str, *, language_id: int, country_id: int, strict: bool = True) -> None:
    """Counts one use of the code, in every language row of the same coupon. Call inside the order's transaction.

    `strict=False` is for an order that is already paid: the discount stands even if the last use went to somebody
    else a moment ago; the count just stops at zero."""
    with transaction.atomic():
        description = find(code, language_id=language_id, country_id=country_id, for_update=True)
        if description is None:
            if strict:
                raise PromoError("Your promo code is invalid.")
            return
        coupon = description.coupon
        if strict:
            coupon = check(description)
        if _remaining(description.recurrence) is None:
            return
        rows = list(CouponDescription.objects.select_for_update().filter(coupon=coupon, is_deleted=False))
        for row in rows:
            left = _remaining(row.recurrence)
            if left is not None:
                row.recurrence = str(max(left - 1, 0))
                row.updated_at = timezone.now()
                row.save(update_fields=["recurrence", "updated_at"])
