"""Coupon discounts shown on storefront product cards (Laravel `Helper::getProductPromocodeDiscount`).

A vendor's coupon is stored once per store with the SKUs it was made for (`coupons.product_sku` holds a JSON list),
a list of valid dates (`validity_matrix`, JSON list of "Y-m-d") and a type on its description row.

What changed against Laravel (each one is a bug there, flagged in the migration doc for the client):
- deleted coupons no longer apply (Laravel never looked at `is_deleted`);
- a coupon made for specific SKUs applies to those SKUs only (Laravel applied it to the whole store);
- a percentage coupon without a cap is not capped (Laravel turned it into a 0 discount);
- the "percentage" / "porcentaje" spellings count as percent (Laravel only knew "percent");
- the discounted price never goes below zero.
"""

import json
from dataclasses import dataclass

from django.utils import timezone

from apps.catalog.models import Product

from .models import CouponDescription

ENGLISH = 1
PERCENT_TYPES = {"percent", "percentage", "porcentaje", "por ciento"}
ALL_PRODUCTS = {"", "0"}  # what the vendor form stores when no product was picked


@dataclass(frozen=True)
class PromoDiscount:
    amount: float = 0
    kind: str | None = None
    value: float = 0


NO_DISCOUNT = PromoDiscount()


def _json_list(raw: str | None) -> list:
    try:
        parsed = json.loads(raw) if raw else []
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def _covers(coupon, sku: str | None) -> bool:
    """True when the coupon is store wide, or lists this product's SKU."""
    raw = (coupon.product_sku or "").strip()
    if raw in ALL_PRODUCTS:
        return True
    listed = {str(item).strip() for item in _json_list(raw)}
    if listed <= ALL_PRODUCTS:
        return True
    return bool(sku) and sku.strip() in listed


def _discount_for(coupon, kind: str, special_price: float) -> PromoDiscount:
    value = float(coupon.value or 0)
    if kind.lower() in PERCENT_TYPES:
        amount = special_price * value * 0.01
        if coupon.max_value:  # empty or 0 means "no cap"
            amount = min(amount, float(coupon.max_value))
    else:
        amount = value
    return PromoDiscount(amount=amount, kind=kind, value=value)


def promo_discounts(products: list[Product]) -> dict[int, PromoDiscount]:
    """{product_id: discount} for products that have a valid coupon today. One query for the whole page."""
    if not products:
        return {}
    store_ids = {p.store_id for p in products}
    today = timezone.now().date().isoformat()
    rows = (
        CouponDescription.objects.filter(is_deleted=False, coupon__is_deleted=False, coupon__store_id__in=store_ids)
        .select_related("coupon")
        .order_by("-coupon__created_at", "-coupon_id", "language_id")
    )
    latest: dict[int, list[tuple]] = {}
    seen: set[int] = set()
    for row in rows:  # one entry per coupon: the English description when there is one
        if row.coupon_id in seen and row.language_id != ENGLISH:
            continue
        seen.add(row.coupon_id)
        latest.setdefault(row.coupon.store_id, []).append((row.coupon, row.type or ""))

    out: dict[int, PromoDiscount] = {}
    for product in products:
        for coupon, kind in latest.get(product.store_id, []):
            if not _covers(coupon, product.product_sku):
                continue
            if today in {str(day) for day in _json_list(coupon.validity_matrix)}:
                out[product.pk] = _discount_for(coupon, kind, float(product.special_price or 0))
            break  # the newest coupon that covers the product decides, valid today or not (as Laravel)
    return out
