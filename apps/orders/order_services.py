"""Changing the status of an order item and handing over a self pickup order.

Laravel let any signed-in user (a customer too) set any status on any order item by id, in any order, and it marked a
self pickup order delivered without the pickup code (the code was only asked for by the admin screen). It also
matched a pickup code across ALL orders when no order was named. Here:

* only a user who may see the item can change it (`order_items_visible_to`);
* the status only moves forward (ordered, packed, shipped, delivered) or to cancelled; delivered and cancelled
  are final;
* a delivery order is never "ready for pickup", a pickup order is never "shipped";
* a pickup order is only delivered with its pickup code, for that order, with a limit on wrong codes."""

import hmac
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.notifications.models import Notification

from .models import Order, OrderItem
from .order_scopes import order_items_visible_to


class OrderError(ValueError):
    """A refusal with a message that is safe to show."""


# How far along each status is. Moving to a higher number is allowed, going back is not.
RANK = {"ordered": 0, "packed": 1, "pickup_ready": 2, "shipped": 2, "in transit": 3, "delivered": 4, "picked up": 4}
FINAL = ("delivered", "picked up", "cancelled", "expired")
DELIVERY_ONLY = ("shipped", "in transit")
PICKUP_ONLY = ("pickup_ready", "picked up")
DATE_FIELD = {
    "packed": "packedDate",
    "shipped": "shipDate",
    "in transit": "inTransitDate",
    "delivered": "deliveredDate",
    "cancelled": "cancelDate",
    "pickup_ready": "pickupReadyDate",
    "picked up": "pickedUpDate",
}
MAX_WRONG_CODES = 10
CODE_LOCK_SECONDS = 15 * 60

TITLE = {"en": "Order {status}", "es": "Pedido {status}"}
BODY = {
    "en": "Your order item #{item} has been {status}.",
    "es": "Su artículo del pedido #{item} ha sido {status}.",
}
VENDOR_BODY = {
    "en": "Order containing ({product}) has been {status}.",
    "es": "El pedido que contiene ({product}) ha sido {status}.",
}
STATUS_WORDS = {
    "es": {
        "ordered": "realizado",
        "packed": "empacado",
        "shipped": "enviado",
        "in transit": "en tránsito",
        "delivered": "entregado",
        "cancelled": "cancelado",
        "pickup_ready": "listo para recoger",
        "picked up": "recogido",
    }
}


def _item(actor, country_id: int, item_id) -> OrderItem:
    item = (
        order_items_visible_to(actor, country_id)
        .select_related("order", "product")
        .filter(pk=item_id if str(item_id).isdigit() else 0)
        .select_for_update()
        .first()
    )
    if item is None:
        raise OrderError("Order not found")
    return item


def check_move(item: OrderItem, new_status: str) -> None:
    current = item.status or "ordered"
    if new_status not in (*RANK, "cancelled"):
        raise OrderError("The status is not valid.")
    if current == new_status:
        raise OrderError("The order is already in this status.")
    if current in FINAL:
        raise OrderError(f"A {current} order cannot be changed.")
    pickup = bool(item.order.is_self_pickup)
    if (pickup and new_status in DELIVERY_ONLY) or (not pickup and new_status in PICKUP_ONLY):
        raise OrderError("This status is not used for this kind of order.")
    if new_status != "cancelled" and RANK.get(current, 0) > RANK[new_status]:
        raise OrderError("An order cannot go back to an earlier status.")


@transaction.atomic
def change_status(*, actor, country_id: int, item_id, status, language: str = "en") -> OrderItem:
    new_status = str(status or "").strip().lower().replace("pickup ready", "pickup_ready")
    if not new_status:
        raise OrderError("The status field is required.")
    item = _item(actor, country_id, item_id)
    check_move(item, new_status)
    if new_status in ("delivered", "picked up") and item.order.is_self_pickup and not item.order.pickup_otp_verified_at:
        raise OrderError("A pickup order is delivered with the customer's pickup code.")
    now = timezone.now()
    item.status, item.updated_at = new_status, now
    update = ["status", "updated_at"]
    if field := DATE_FIELD.get(new_status):
        setattr(item, field, now)
        update.append(field)
    item.save(update_fields=update)
    if new_status not in ("pickup_ready",):
        _notify(item, new_status, now)
    return item


MAX_EXPIRY_YEARS = 2


@transaction.atomic
def set_pickup_expiry(*, actor, country_id: int, item_id, timestamp) -> OrderItem:
    """`order/change_status {order_item_id, pickup_expiry_date}` (Unix time): the last moment the customer may collect.

    Laravel took any number for any order item. Here it must be a pick-up item that is not finished, and a time in
    the future but not years away. The daily job `package_pickup_expiry` warns about it and closes the item."""
    text = str(timestamp).strip()
    if not text.isascii() or not text.isdigit() or len(text) > 12:
        raise OrderError("The pickup expiry date is not valid.")
    when = datetime.fromtimestamp(int(text), tz=dt_timezone.utc)
    now = timezone.now()
    if when <= now or when > now + timedelta(days=366 * MAX_EXPIRY_YEARS):
        raise OrderError("The pickup expiry date is not valid.")
    item = _item(actor, country_id, item_id)
    if not item.order.is_self_pickup:
        raise OrderError("This status is not used for this kind of order.")
    if (item.status or "ordered") in FINAL:
        raise OrderError(f"A {item.status} order cannot be changed.")
    item.pickupExpiryDate, item.updated_at = when, now
    item.save(update_fields=["pickupExpiryDate", "updated_at"])
    return item


def _notify(item: OrderItem, status: str, now) -> None:
    """The customer's notification (and the vendor's when it is shipped or picked up), in English and Spanish."""
    from apps.locations.models import Language

    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=("en", "es"))}
    rows = []
    for code, language in languages.items():
        word = STATUS_WORDS.get(code, {}).get(status, status)
        base = {"country_id": item.order.country_id, "language": language, "created_at": now, "updated_at": now}
        rows.append(
            Notification(
                **base,
                type="order_status",
                type_id=item.order_id,
                user_id=item.order.user_id,
                title=TITLE[code].format(status=word),
                data=BODY[code].format(item=item.custom_order_item_id, status=word),
            )
        )
        if status in ("shipped", "picked up"):
            rows.append(
                Notification(
                    **base,
                    type="vendor_order_status",
                    type_id=item.product_id,
                    user_id=item.product.created_by,
                    title=TITLE[code].format(status=word),
                    data=VENDOR_BODY[code].format(product=item.product_id, status=word),
                )
            )
    Notification.objects.bulk_create(rows)


def _attempts_key(order_id: int) -> str:
    return f"pickup-code-attempts:{order_id}"


def verify_pickup_code(*, actor, country_id: int, custom_order_id, code: str) -> dict:
    """Hands a self pickup order over: with the right code every item still open is marked delivered."""
    order_id = str(custom_order_id or "").strip()
    code = str(code or "").strip()
    if not order_id:
        raise OrderError("The order id field is required.")
    if not (code.isdigit() and len(code) == 6):
        raise OrderError("The otp must be 6 digits.")
    visible = order_items_visible_to(actor, country_id).filter(order__custom_order_id=order_id)
    order_pk = visible.values_list("order_id", flat=True).first()
    if order_pk is None:
        raise OrderError("Invalid or already used OTP.")
    if cache.get(_attempts_key(order_pk), 0) >= MAX_WRONG_CODES:
        raise OrderError("Too many wrong codes. Please try again later.")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_pk)
        right = bool(order.is_self_pickup) and not order.pickup_otp_verified_at and order.pickup_otp
        if not right or not hmac.compare_digest(str(order.pickup_otp), code):
            cache.set(_attempts_key(order_pk), cache.get(_attempts_key(order_pk), 0) + 1, timeout=CODE_LOCK_SECONDS)
            raise OrderError("Invalid or already used OTP.")
        now = timezone.now()
        order.pickup_otp_verified_at, order.pickup_otp_verified_by = now, actor.pk
        order.save(update_fields=["pickup_otp_verified_at", "pickup_otp_verified_by"])
        open_items = list(
            OrderItem.objects.select_related("order", "product").filter(order=order).exclude(status__in=FINAL)
        )
        for item in open_items:
            item.status, item.deliveredDate, item.updated_at = "delivered", now, now
            item.save(update_fields=["status", "deliveredDate", "updated_at"])
            _notify(item, "delivered", now)
    cache.delete(_attempts_key(order_pk))
    return {"order_id": order.pk, "custom_order_id": order.custom_order_id, "items_updated": len(open_items)}
