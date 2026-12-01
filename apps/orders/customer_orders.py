"""The shopper's order pages (storefront Phase 4): `my-orders`, `my-membership-orders`,
`order/detail`, `re-order/products`.

Every query starts from the signed-in shopper's own orders. Laravel's `order/detail/{id}` and `order/invoice/{id}`
did not: anybody signed in could read any order by its id (the address, the phone number, the card brand and last
digits). A foreign or unknown order id now answers like an unknown one.
"""

from datetime import timedelta

from django.db.models import Exists, Min, OuterRef, Q
from django.utils import timezone

from apps.catalog.models import AttributeDescription, AttributeValueDescription, ProductDescription, Review
from apps.common.api import laravel_datetime
from apps.common.storefront import clean_text
from apps.payments.models import Payment
from apps.payments.payment_gateway import GatewayError, get_gateway
from apps.vendors.models import StoreAddress

from . import customer_parts as parts
from . import pickup_services
from .models import Order, OrderItem

OPEN_STATUSES = parts.OPEN
MAX_KEYWORD = 100


def _clean_keyword(raw) -> str | None:
    text = str(raw).strip() if raw is not None and not isinstance(raw, (dict, list)) else ""
    return None if not text or text.lower() == "all" else text[:MAX_KEYWORD]


def _search(qs, keyword: str, language_id: int):
    named = ProductDescription.objects.filter(
        product_id=OuterRef("product_id"), language_id=language_id, product_name__icontains=keyword
    )
    shop = StoreAddress.objects.filter(
        store_id=OuterRef("product__store_id"), language_id=language_id, store_name__icontains=keyword
    )
    return qs.filter(Q(custom_order_item_id__icontains=keyword) | Exists(named) | Exists(shop))


def _status(qs, status: str, user):
    if status == "open":
        return qs.filter(status__in=OPEN_STATUSES)
    if status == "close":
        return qs.filter(status__in=("delivered", "cancelled"))
    if status == "cancel":
        return qs.filter(status="cancelled")
    if status == "reviewed":
        reviewed = Review.objects.filter(product_id=OuterRef("product_id"), user=user)
        return qs.filter(status="delivered").filter(Exists(reviewed))
    if status == "reorder":
        return qs.filter(status="delivered")
    return qs


def _item_row(item: OrderItem, *, order: Order) -> dict:
    return {
        "id": item.pk,
        "product_id": item.product_id,
        "order_id": item.order_id,
        "custom_order_id": order.custom_order_id,
        "custom_order_item_id": item.custom_order_item_id,
        "price": f"{item.price:.2f}",
        "currency": item.currency,
        "quantity": item.quantity,
        "status": item.status,
        "address_id": order.address_id,
        "is_self_pickup": order.is_self_pickup,
        "product_variants": item.product_variants,
        "order_storage": parts.storage_of(item.order_storage),
        "orderDate": laravel_datetime(order.created_at),
        "packedDate": laravel_datetime(item.packedDate),
        "shipDate": laravel_datetime(item.shipDate),
        "inTransitDate": laravel_datetime(item.inTransitDate),
        "deliveredDate": laravel_datetime(item.deliveredDate),
        "cancelDate": laravel_datetime(item.cancelDate),
    }


def _recurring(item: OrderItem, order: Order):
    own = parts.read_json(item.recurring_details)
    whole = parts.read_json(order.recurring_details)
    return parts.with_start_dates(own or whole or None, order.created_at)


def _fill_common(rows: list[dict], items: list[OrderItem], user, language_id: int, *, with_items: bool):
    """The parts both order lists add to every row: address, pickup person, product and the order's money."""
    order_of = {i.pk: i.order for i in items}
    ids = list({i.order_id for i in items})
    calculated = parts.summaries(ids, with_items=with_items)
    addresses = parts.address_records({o.address_id for o in order_of.values() if o.address_id})
    pickup = pickup_services.record(pickup_services.mine(user))
    cards = parts.product_cards({i.product_id for i in items}, language_id)
    for row, item in zip(rows, items, strict=True):
        order = order_of[item.pk]
        row["address"] = addresses.get(order.address_id) if order.address_id else None
        row["is_self_pickup"] = order.is_self_pickup == 1
        row["self_pickup"] = pickup if order.is_self_pickup == 1 else None
        card = cards.get(item.product_id)
        if card is not None:
            card = {**card, "product_variants": item.product_variants, "order_storage": row["order_storage"]}
        row["product"] = card
        row["order_details"] = calculated.get(item.order_id)
        if item.status in OPEN_STATUSES:
            row["cancellableDate"] = (
                laravel_datetime(order.created_at + timedelta(days=1)) if order.created_at else None
            )
    return calculated


def my_orders(user, *, language_id: int, page: int, per_page: int, status: str, order_type: str, keyword, days: int):
    base = OrderItem.objects.filter(order__user=user).select_related("order")
    if order_type == "recurring":
        base = base.filter(Q(is_recurring=True) | Q(order__is_recurring=True))
    elif order_type == "normal":
        base = base.filter(is_recurring=False, order__is_recurring=False)
    if (kw := _clean_keyword(keyword)) is not None:
        base = _search(base, kw, language_id)
    if days > 0:
        base = base.filter(created_at__gte=timezone.now() - timedelta(days=days))
    base = _status(base, status, user)
    total = base.count()
    items = list(base.order_by("-id")[(page - 1) * per_page : page * per_page])
    rows = [_item_row(i, order=i.order) for i in items]
    for row, item in zip(rows, items, strict=True):
        row["pickup_otp"] = item.order.pickup_otp
        row["pickup_otp_verified_at"] = laravel_datetime(item.order.pickup_otp_verified_at)
        row["is_recurring"] = bool(item.is_recurring or item.order.is_recurring)
        row["order_type"] = "recurring" if row["is_recurring"] else "normal"
        row["recurring_details"] = _recurring(item, item.order)
        row["stripe_subscription_id"] = item.stripe_subscription_id
    calculated = _fill_common(rows, items, user, language_id, with_items=True)
    for row, item in zip(rows, items, strict=True):
        found = next(
            (p for p in (calculated.get(item.order_id) or {}).get("products", []) if p["order_item_id"] == item.pk),
            None,
        )
        row["price_details"] = found or _stored_price_details(item)
        order = calculated.get(item.order_id)
        if order and order["items_quantity"] > 0:
            row["order_details"] = {**order, "currency": item.order.currency or item.currency}
            row["order_details"].pop("products", None)
        else:
            row["order_details"] = _stored_order_details(item.order)
    return rows, total


def _stored_price_details(item: OrderItem) -> dict:
    qty = max(1, int(item.quantity or 0))
    total = float(item.price)
    return {
        "unit_price": f"{total / qty:.2f}",
        "quantity": int(item.quantity or 0),
        "sub_total": f"{total:.2f}",
        "discount": "0.00",
        "total": f"{total:.2f}",
    }


def _stored_order_details(order: Order) -> dict:
    fee = float(order.delivery_fee) if order.delivery_fee and float(order.delivery_fee) > 0 else 0
    paid = float(order.total_amount or 0) or float(order.amount or 0)
    return {
        "items_quantity": sum(order.orderitem_set.values_list("quantity", flat=True)),
        "sub_total": f"{float(order.amount or 0):.2f}",
        "discounts": f"{float(order.discount_price or 0):.2f}",
        "delivery": f"{fee:.2f}" if fee > 0 else "free",
        "tax_value": f"{float(order.estimated_tax or 0):.2f}",
        "estimated_total": f"{paid:.2f}",
        "currency": order.currency,
    }


def my_membership_orders(user, *, language_id: int, page: int, per_page: int, status: str, keyword):
    base = OrderItem.objects.filter(order__user=user, is_recurring=True).select_related("order")
    if (kw := _clean_keyword(keyword)) is not None:
        base = _search(base, kw, language_id)
    if status == "open":
        base = base.filter(status__in=OPEN_STATUSES)
    elif status == "close":
        base = base.filter(status__in=("delivered", "cancelled"))
    elif status == "cancel":
        base = base.filter(status="cancelled")
    total = base.count()
    items = list(base.order_by("-id")[(page - 1) * per_page : page * per_page])
    rows = [_item_row(i, order=i.order) for i in items]
    for row, item in zip(rows, items, strict=True):
        row["stripe_subscription_id"] = item.stripe_subscription_id
        row["is_recurring"] = True
        row["recurring_details"] = _recurring(item, item.order)
        row["subscription_status"] = item.subscription_status
        row["next_billing_date"] = laravel_datetime(item.next_billing_date)
        row["skipped_billing_date"] = laravel_datetime(item.skipped_billing_date)
    _fill_common(rows, items, user, language_id, with_items=False)
    for row, item in zip(rows, items, strict=True):
        if row["product"] is not None:
            row["product"]["quantity"] = int(item.quantity or 0)  # the subscribed quantity, not the product's stock
    return rows, total


# ---- one order -------------------------------------------------------------------------------------------------


def _attributes(order_storage, language_id: int) -> list[dict]:
    pairs = [
        (int(c["attr_id"]), int(c["attribute_value_id"]))
        for c in (order_storage or [])
        if isinstance(c, dict)
        and str(c.get("attr_id", "")).isdigit()
        and str(c.get("attribute_value_id", "")).isdigit()
    ]
    if not pairs:
        return []
    names = dict(
        AttributeDescription.objects.filter(
            attribute_id__in={a for a, _ in pairs}, language_id=language_id
        ).values_list("attribute_id", "attribute_name")
    )
    values = {
        (a, v): n
        for a, v, n in AttributeValueDescription.objects.filter(
            attribute_id__in={a for a, _ in pairs},
            attribute_value_id__in={v for _, v in pairs},
            language_id=language_id,
        ).values_list("attribute_id", "attribute_value_id", "attribute_value_name")
    }
    return [
        {"attribute_name": names[a], "attribute_value": values[(a, v)]}
        for a, v in pairs
        if a in names and (a, v) in values
    ]


def _charge(transaction_id: str | None):
    """The card charge behind a payment, or None (a Stripe outage must not break the whole page, as it did)."""
    if not transaction_id:
        return None
    try:
        return get_gateway().charge_of(transaction_id)
    except GatewayError:
        return None


def order_detail(user, custom_order_id: str, *, language_id: int) -> dict:
    text = clean_text(str(custom_order_id or ""))[:100]
    order = Order.objects.filter(custom_order_id=text, user=user).select_related("payment").first()
    if order is None:  # unknown, or somebody else's: the same answer
        return {"status": True, "data": [], "payment_detail": None, "code": 200}
    items = list(OrderItem.objects.filter(order=order).order_by("id"))
    calculated = (parts.summaries([order.pk], with_items=True).get(order.pk)) or None
    cards = parts.product_cards({i.product_id for i in items}, language_id)
    addresses = parts.address_records({order.address_id} if order.address_id else set())
    pickup = pickup_services.record(pickup_services.mine(user))
    data, quantity = [], 0
    for item in items:
        row = _item_row(item, order=order)
        row["pickup_otp"] = order.pickup_otp
        row["pickup_otp_verified_at"] = laravel_datetime(order.pickup_otp_verified_at)
        row["price_details"] = next(
            (p for p in (calculated or {}).get("products", []) if p["order_item_id"] == item.pk), None
        )
        card = cards.get(item.product_id)
        if card is not None:
            attributes = _attributes(row["order_storage"] or [], language_id)
            card = {
                **card,
                "product_variants": item.product_variants,
                "order_storage": row["order_storage"],
                "attributes": attributes,
            }
            row["attributes"] = attributes
            quantity += item.quantity
            row["address"] = addresses.get(order.address_id) if order.address_id else None
            row["is_self_pickup"] = order.is_self_pickup == 1
            row["self_pickup"] = pickup if order.is_self_pickup == 1 else None
            row["product"] = card
        data.append(row)
    payment = _payment_detail(order, order.payment, calculated, quantity)
    return {"status": True, "data": data, "payment_detail": payment, "code": 200}


def _payment_detail(order: Order, payment: Payment, calculated, quantity: int) -> dict:
    detail = {
        "amount": float(order.amount),
        "discount_price": float(order.discount_price) if order.discount_price is not None else None,
        "estimated_tax": float(order.estimated_tax) if order.estimated_tax is not None else None,
        "total_amount": float(order.total_amount) if order.total_amount is not None else None,
        "currency": payment.currency,
        "status": payment.status,
        "delivery_fee": f"{order.delivery_fee:.2f}" if order.delivery_fee is not None else None,
        "transaction_id": payment.transaction_id,
        "items_quantity": quantity,
    }
    if calculated and calculated["items_quantity"] > 0:
        shown = {k: v for k, v in calculated.items() if k != "products"}
        detail["amount"] = float(shown["sub_total"].replace(",", ""))
        detail["discount_price"] = float(shown["discounts"].replace(",", ""))
        detail["estimated_tax"] = shown["tax_value"]
        detail["total_amount"] = shown["estimated_total"]
        detail["order_details"] = shown
    detail["paymentDetails"] = _charge(payment.transaction_id)
    return detail


# ---- buy again --------------------------------------------------------------------------------------------------


def reorder_products(user, *, country_id: int, language_id: int, page: int, per_page: int):
    """Products the shopper already received, one row per product, with the choices they made."""
    delivered = OrderItem.objects.filter(order__user=user, status="delivered", product__country_id=country_id)
    firsts = delivered.values("product_id").annotate(first=Min("id")).order_by("first")
    count = firsts.count()  # products, not items: the page numbers follow the rows that are returned
    first_ids = [row["first"] for row in firsts[(page - 1) * per_page : page * per_page]]
    chosen = list(OrderItem.objects.filter(pk__in=first_ids).order_by("id"))
    cards = parts.product_cards({i.product_id for i in chosen}, language_id)
    data = []
    for item in chosen:
        card = cards.get(item.product_id)
        if card is None:
            continue
        storage = parts.storage_of(item.order_storage)
        attributes = []
        for choice in storage or []:
            if not isinstance(choice, dict):
                continue
            pairs = _attributes([choice], language_id)
            if pairs:
                attributes.append(
                    {
                        "attr_id": choice["attr_id"],
                        "attribute_name": pairs[0]["attribute_name"],
                        "attribute_value_id": choice["attribute_value_id"],
                        "attribute_value": pairs[0]["attribute_value"],
                    }
                )
        data.append(
            {**card, "product_variants": item.product_variants, "order_storage": storage, "attributes": attributes}
        )
    return data, count
