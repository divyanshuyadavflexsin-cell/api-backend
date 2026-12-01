"""Pieces the shopper's order pages share (storefront Phase 4): what an order cost, its product card, its address.

`summaries` is Laravel's `getMembershipOrderDetails`: the same shape the cart draws as `order_detials`. One difference,
on purpose: Laravel re-priced every placed order with TODAY's catalogue price, so an order paid last year showed a
different amount as soon as the shop changed the price. Here the unit price and discount stored with the order item
(`order_item_details`) are used; only orders that have none (very old or imported ones) fall back to the old way.
"""

import json
from datetime import date, datetime

from django.utils import timezone

from apps.catalog.models import Product, ProductDescription, ProductVariant
from apps.common.api import laravel_datetime
from apps.common.php_serialize import read_php_value
from apps.configuration.models import AppSetting
from apps.locations.models import Address, Country, State
from apps.payments.models import Discount
from apps.shopping.cart_payload import number_format, php_round
from apps.vendors.models import Store, StoreAddress

from .models import OrderItem, OrderItemDetail

FIXED = {"fix", "reparar"}
OPEN = ("ordered", "packed", "shipped", "in transit")


def read_json(raw):
    if raw in (None, ""):
        return None
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def storage_of(raw):
    """`order_storage`: PHP-serialized by Laravel, JSON when written here. `false` when there is none, as before."""
    data = read_php_value(raw, default=None) if isinstance(raw, str) and raw else None
    if isinstance(data, dict):
        data = list(data.values())
    return data if isinstance(data, list) and data else False


def _day(raw) -> date | None:
    if isinstance(raw, datetime):
        return timezone.localtime(raw).date() if timezone.is_aware(raw) else raw.date()
    if isinstance(raw, date):
        return raw
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def start_date(detail: dict, ordered_at) -> str:
    """A membership starts the day of the order, unless its offer starts later."""
    ordered = _day(ordered_at) or timezone.now().date()
    promo = _day(detail.get("start_date")) if detail.get("start_date") else None
    return (promo if promo and promo > ordered else ordered).isoformat()


def with_start_dates(details, ordered_at):
    """Recurring details (one dict, or a list of them) with `start_date` resolved against the order date."""
    if isinstance(details, dict) and "product_id" in details:
        return {**details, "start_date": start_date(details, ordered_at)}
    if isinstance(details, list):
        return [{**d, "start_date": start_date(d, ordered_at)} if isinstance(d, dict) else d for d in details]
    return details


def _f(raw) -> float:
    try:
        return float(raw or 0)
    except (TypeError, ValueError):
        return 0.0


def _amounts(rd: dict | None, sub_total: float, qty: int) -> tuple[float, float]:
    """(first order discount, next order discount) of a membership item."""
    if not rd:
        return 0.0, 0.0
    first_type = str(rd.get("first_order_type") or "percentage").lower()
    next_type = str(rd.get("recurring_type") or "percentage").lower()
    first = (
        sub_total * _f(rd.get("first_order_value")) / 100
        if first_type == "percentage"
        else _f(rd.get("first_order_value")) * qty
    )
    nxt = (
        sub_total * _f(rd.get("recurring_value")) / 100
        if next_type == "percentage"
        else _f(rd.get("recurring_value")) * qty
    )
    return first, nxt


def summaries(order_ids: list[int], *, with_items: bool = False) -> dict[int, dict]:
    """{order id: order_details} as the cart page's `order_detials`, with a per product list when `with_items`."""
    if not order_ids:
        return {}
    from .models import Order

    app = AppSetting.objects.filter(pk=1).first()
    orders = {o.pk: o for o in Order.objects.filter(pk__in=order_ids)}
    items = list(OrderItem.objects.filter(order_id__in=order_ids).order_by("id"))
    stored = {d.order_item_id: d for d in OrderItemDetail.objects.filter(order_item__in=items)}
    product_ids = {i.product_id for i in items}
    products = {p.pk: p for p in Product.objects.filter(pk__in=product_ids)}
    kinds: dict[int, tuple[float, str]] = {}
    for d in ProductDescription.objects.filter(product_id__in=product_ids).order_by("-language_id"):
        kinds[d.product_id] = (d.discount or 0, d.discount_type)
    names = dict(
        Discount.objects.filter(pk__in={k[1] for k in kinds.values() if k[1]}).values_list("pk", "discount_type")
    )
    variants = dict(
        ProductVariant.objects.filter(
            pk__in={int(i.product_variants) for i in items if str(i.product_variants or "").isdigit()}, is_deleted=0
        ).values_list("pk", "price")
    )

    by_order: dict[int, list[OrderItem]] = {}
    for item in items:
        by_order.setdefault(item.order_id, []).append(item)

    result: dict[int, dict] = {}
    for order_id, order in orders.items():
        order_map: dict[int, dict] = {}
        loaded = read_json(order.recurring_details)
        if isinstance(loaded, dict) and "product_id" in loaded:
            loaded = [loaded]
        for d in loaded if isinstance(loaded, list) else []:
            if isinstance(d, dict) and d.get("product_id"):
                order_map[int(d["product_id"])] = d

        quantity = 0
        every_item_stored = True
        sub_total = discounts = taxes = recurring_total = first_total = next_total = 0.0
        discount_type = ""
        recurring_details: list[dict] = []
        per_item: list[dict] = []
        for item in by_order.get(order_id, []):
            qty = int(item.quantity or 0)
            quantity += qty
            rd = read_json(item.recurring_details) if item.recurring_details else None
            rd = rd if isinstance(rd, dict) else order_map.get(item.product_id)
            product = products.get(item.product_id)
            saved = stored.get(item.pk)
            if saved is not None:
                unit = float(saved.amount)
            else:
                unit = float(item.price) / max(1, qty)
                variant_price = (
                    variants.get(int(item.product_variants)) if str(item.product_variants or "").isdigit() else None
                )
                if variant_price and float(variant_price) > 0:
                    unit = float(variant_price)
                elif product is not None and _f(product.price) > 0:
                    unit = float(product.price)
            line = unit * qty
            sub_total += line
            kind_label = ""
            if rd:
                first, nxt = _amounts(rd, line, qty)
                phase = rd.get("discount_phase") or "first_order"
                computed = nxt if phase == "recurring" else first
                kind_label = "Recurring"
                recurring_total += computed
                first_total += first
                next_total += nxt
                recurring_details.append({**rd, "start_date": start_date(rd, order.created_at)})
            else:
                computed = 0.0
                rate, kind_id = kinds.get(item.product_id, (0, None))
                label = names.get(kind_id) if kind_id else None
                if label:
                    discount_type = kind_label = label
                    computed = _f(rate) * qty if label.lower() in FIXED else line * _f(rate) / 100
            every_item_stored = every_item_stored and saved is not None
            discount = float(saved.discount_price) * qty if saved is not None else computed
            discounts += discount
            rate_tax = _f(product.tax_on_product) if product is not None else 0.0
            tax = (line - discount) * rate_tax / 100
            taxes += tax
            if with_items:
                net = line - discount
                per_item.append(
                    {
                        "order_item_id": item.pk,
                        "product_id": item.product_id,
                        "quantity": qty,
                        "unit_price": f"{unit:.2f}",
                        "sub_total": f"{line:.2f}",
                        "discount": f"{discount:.2f}",
                        "discountType": kind_label,
                        "discounted_unit_price": f"{net / max(1, qty):.2f}",
                        "discounted_price": f"{net:.2f}",
                        "tax_percentage": rate_tax,
                        "tax_value": php_round(tax),
                        "total": php_round(net + tax),
                    }
                )
        if every_item_stored and order.discount_price is not None:
            # a promo code is taken off the whole order, not off one line: what the order stored beyond its lines
            extra = float(order.discount_price) - discounts
            if extra > 0.005:
                discounts += extra
        discounts = php_round(discounts)
        fee = float(order.delivery_fee) if order.delivery_fee and float(order.delivery_fee) > 0 else 0.0
        total = php_round(sub_total - discounts + fee)
        details = {
            "items_quantity": quantity,
            "theians_used": f"{app.theians_used_cost:.2f}" if app else "0.00",
            "sub_total": number_format(sub_total),
            "delivery": f"{fee:.2f}" if fee > 0 else "free",
            "discounts": number_format(discounts),
            "discountType": discount_type,
            "estimated_taxes": taxes,
            "tax_value": php_round(taxes),
            "estimated_total": php_round(total + taxes),
            "is_recurring": bool(recurring_details),
            "recurring_discount": f"{recurring_total:.2f}",
            "first_order_discount": f"{first_total:.2f}",
            "next_order_discount": f"{next_total:.2f}",
            "recurring_details": recurring_details,
        }
        if with_items:
            details["products"] = per_item
        result[order_id] = details
    return result


def address_records(address_ids: set[int]) -> dict[int, dict]:
    rows = list(Address.objects.filter(pk__in=address_ids))  # an order keeps its address even after it is deleted
    countries = dict(
        Country.objects.filter(pk__in={a.country_id for a in rows if a.country_id}).values_list("pk", "name")
    )
    states = dict(State.objects.filter(pk__in={a.state_id for a in rows if a.state_id}).values_list("pk", "name"))
    return {
        a.pk: {
            "id": a.pk,
            "user_id": a.user_id,
            "country_id": a.country_id,
            "address": a.address,
            "address_1": a.address_1,
            "full_name": a.full_name,
            "landmark": a.landmark,
            "neighborhood": a.neighborhood,
            "city": a.city,
            "township": a.township,
            "state_id": a.state_id,
            "zip_code": a.zip_code,
            "lat": a.lat,
            "lng": a.lng,
            "calling_code": a.calling_code,
            "mobile": a.mobile,
            "language_id": a.language_id,
            "is_default": 1 if a.is_default else 0,
            "is_deleted": int(a.is_deleted),
            "created_at": laravel_datetime(a.created_at),
            "updated_at": laravel_datetime(a.updated_at),
            "country_name": countries.get(a.country_id, ""),
            "state_name": states.get(a.state_id, ""),
        }
        for a in rows
    }


def _store(store_id: int, mobile, rows: list[StoreAddress]) -> dict:
    return {
        "id": store_id,
        "mobile": mobile,
        "store_address": [
            {
                "id": r.pk,
                "store_id": r.store_id,
                "language_id": r.language_id,
                "dir_name": r.dir_name,
                "store_logo": r.store_logo,
                "store_name": r.store_name,
                "latitude": r.latitude,
                "longitude": r.longitude,
                "country_id": r.country_id,
                "state_id": r.state_id,
                "address_line_1": r.address_line_1,
                "address_1": r.address_1,
                "address_2": r.address_2,
                "city": r.city,
                "township": r.township,
                "neighborhood": r.neighborhood,
                "is_deleted": int(r.is_deleted),
                "created_at": laravel_datetime(r.created_at),
                "updated_at": laravel_datetime(r.updated_at),
            }
            for r in rows
        ],
    }


def product_cards(product_ids: set[int], language_id: int) -> dict[int, dict]:
    """The `product` an order line shows: Laravel's column list, the store's name and the store with its addresses.
    A product that is deleted, switched off or has no text in the language is simply absent (as before)."""
    products = {p.pk: p for p in Product.objects.filter(pk__in=product_ids, is_deleted=False, status=True)}
    described = {
        d.product_id: d
        for d in ProductDescription.objects.filter(product_id__in=products, language_id=language_id).order_by("-id")
    }
    store_ids = {p.store_id for p in products.values()}
    stores = {s.pk: s for s in Store.objects.filter(pk__in=store_ids)}
    addresses: dict[int, list[StoreAddress]] = {}
    for row in StoreAddress.objects.filter(store_id__in=store_ids).order_by("id"):
        addresses.setdefault(row.store_id, []).append(row)
    out: dict[int, dict] = {}
    for pid, p in products.items():
        d = described.get(pid)
        store = stores.get(p.store_id)
        if d is None or store is None:
            continue
        mine = next((a for a in addresses.get(p.store_id, []) if a.language_id == language_id), None)
        out[pid] = {
            "id": pid,
            "quantity": p.quantity,
            "total_quantity": p.total_quantity,
            "slug": d.slug,
            "store_id": p.store_id,
            "product_id": pid,
            "language_id": d.language_id,
            "product_name": d.product_name,
            "product_code": d.product_code,
            "product_keyword": d.product_keyword,
            "discount_type": d.discount_type,
            "featured_image_name": d.featured_image_name,
            "featured_dir_name": d.featured_dir_name,
            "bar_code": d.bar_code,
            "discount": d.discount,
            "description": d.description,
            "price": f"{float(p.price or 0):.2f}",
            "special_price": p.special_price,
            "product_sku": p.product_sku,
            "created_by": p.created_by,
            "store_name": (mine.store_name if mine else "") or "",
            "store": [_store(p.store_id, store.mobile, addresses.get(p.store_id, []))],
        }
    return out
