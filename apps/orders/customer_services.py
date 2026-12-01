"""What a shopper does to an order of theirs (storefront Phase 4): cancel one item.

Laravel's `order/cancel/{id}` was a GET that changed data, and it cancelled anything the shopper owned: an item
already delivered or cancelled, days after the one-day window the page itself shows (`cancellableDate`). Here only an
item that is still open, ordered less than a day ago, can be cancelled, once.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.locations.models import Language
from apps.notifications.models import Notification

from .models import OrderItem

CANCELLABLE = ("ordered", "packed")
WINDOW = timedelta(days=1)
TITLE = {"en": "Order cancelled", "es": "Pedido cancelado"}
BODY = {"en": "Order containing ({name}) is cancelled", "es": "El pedido que contiene ({name}) está cancelado"}


class CustomerOrderError(ValueError):
    """A refusal with an English message (translated by the view)."""


def cancel_item(user, item_id) -> OrderItem:
    text = str(item_id or "")
    with transaction.atomic():
        item = None
        if text.isascii() and text.isdigit() and len(text) <= 18:
            item = (
                OrderItem.objects.select_for_update(of=("self",))
                .select_related("order", "product")
                .filter(pk=int(text), order__user=user)
                .first()
            )
        if item is None:
            raise CustomerOrderError("You are not authorized to Cancel")
        now = timezone.now()
        if item.status not in CANCELLABLE:
            raise CustomerOrderError("This order can no longer be cancelled.")
        if item.order.created_at and now - item.order.created_at > WINDOW:
            raise CustomerOrderError("The time to cancel this order has passed.")
        item.status, item.cancelDate, item.updated_at = "cancelled", now, now
        item.save(update_fields=["status", "cancelDate", "updated_at"])
        _tell_the_seller(item, now)
    return item


def _tell_the_seller(item: OrderItem, now) -> None:
    from apps.catalog.models import ProductDescription

    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=("en", "es"))}
    rows = []
    for code, language in languages.items():
        described = ProductDescription.objects.filter(product_id=item.product_id, language=language).first()
        name = described.product_name if described else str(item.product_id)
        rows.append(
            Notification(
                country_id=item.order.country_id,
                language=language,
                type="vendor_order_status",
                type_id=item.product_id,
                user_id=item.product.created_by,
                title=TITLE[code],
                data=BODY[code].format(name=name)[:255],
                created_at=now,
                updated_at=now,
            )
        )
    Notification.objects.bulk_create(rows)
