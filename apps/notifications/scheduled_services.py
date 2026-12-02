"""The scheduled notification jobs (Laravel: `app/Console/Commands/*` calling `NotificationController`).

Each job returns a small dict of counts. They are written so that a run can be repeated, missed or overlapped without
harm: a notification is never written twice for the same thing (the English row is the marker), and a missed run is
caught up by the next one.

Differences from Laravel, on purpose:
- the country of a notification is the order's / product's / store's own (Laravel wrote country 1 for everybody);
- a user's notification settings are respected (`pickup_ready`, `pickup_pending`, `pickup_expiry`, `tagged_stores`);
- the Spanish text is written here, not machine-translated at run time (Laravel called Google Translate for every row);
- nothing is returned to or echoed at a web caller: Laravel exposed these jobs as public GET routes
  (`/pickup-ready`, `/delete-notification`, ...), so anybody could trigger them. They are commands now;
- the push message (Firebase) is a separate piece of work: the in-app notification is written, the push is not sent yet.
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import ProductDescription
from apps.locations.models import Language
from apps.orders.models import OrderItem

from . import scheduled_selectors as reads
from .models import Notification

log = logging.getLogger(__name__)
LANGUAGES = ("en", "es")
LOW_STOCK_REPEAT = timedelta(days=7)  # a product that stays low is mentioned again once a week, not every day

TEXT = {
    "ready": {
        "en": ("Order ready for pick up", "Your order item #{item} is ready for pick up."),
        "es": ("Pedido listo para recoger", "Su artículo del pedido #{item} está listo para recoger."),
    },
    "waiting": {
        "en": ("Pick up pending", "Your order item #{item} is waiting to be picked."),
        "es": ("Recogida pendiente", "Su artículo del pedido #{item} está esperando ser recogido."),
    },
    "expiring": {
        "en": ("Pick up expiring", "Your order item #{item} pick up date is about to expire."),
        "es": ("Recogida por vencer", "La fecha de recogida de su artículo del pedido #{item} está por vencer."),
    },
    "expired": {
        "en": ("Pick up has expired", "Your order item #{item} pick up date has expired."),
        "es": ("La recogida ha vencido", "La fecha de recogida de su artículo del pedido #{item} ha vencido."),
    },
    "low_stock": {
        "en": ("Product minimum threshold reached", "Your product item ({name}) has reached minimum threshold value."),
        "es": (
            "Se alcanzó el mínimo del producto",
            "Su producto ({name}) ha alcanzado el valor mínimo de existencias.",
        ),
    },
}


def _languages() -> dict[str, Language]:
    return {row.language_code: row for row in Language.objects.filter(language_code__in=LANGUAGES)}


def _write(*, user_id, country_id, kind, type_id, texts: dict[str, tuple[str, str]], now, languages, repeat_after=None):
    """One notification per language, unless the same one was already written. True when rows were written."""
    marker = texts.get("en") or next(iter(texts.values()))
    seen = Notification.objects.filter(user_id=user_id, type=kind, type_id=type_id, data=marker[1][:255])
    if repeat_after is not None:
        seen = seen.filter(created_at__gte=now - repeat_after)
    if seen.exists():  # deleted by the user's own clean-up setting or not: it was told once
        return False
    rows = [
        Notification(
            user_id=user_id, country_id=country_id, language=languages[code], type=kind, type_id=type_id,
            title=title[:255], data=body[:255], created_at=now, updated_at=now,
        )
        for code, (title, body) in texts.items()
        if code in languages
    ]  # fmt: skip
    Notification.objects.bulk_create(rows)
    return bool(rows)


def _item_texts(stage: str, item: OrderItem) -> dict[str, tuple[str, str]]:
    code = item.custom_order_item_id or str(item.pk)
    return {lang: (title, body.format(item=code)) for lang, (title, body) in TEXT[stage].items()}


def _pickup_alerts(items, stage: str, flag: str, now) -> dict:
    """Tells the customer of each item once per stage."""
    items = list(items)
    off = reads.users_who_turned_off(flag, {i.order.user_id for i in items})
    languages = _languages()
    told = skipped = 0
    for item in items:
        if item.order.user_id in off:
            skipped += 1
            continue
        wrote = _write(
            user_id=item.order.user_id, country_id=item.order.country_id, kind="order_status",
            type_id=item.order_id, texts=_item_texts(stage, item), now=now, languages=languages,
        )  # fmt: skip
        told += wrote
    return {"told": told, "turned off": skipped}


def pickup_ready(now=None) -> dict:
    """Hourly: an order item became ready for pick up (`order/change_status` writes no notification for it)."""
    now = now or timezone.now()
    return _pickup_alerts(reads.ready_items(now), "ready", "pickup_ready", now)


def pickup_waiting(now=None) -> dict:
    """Daily: an item has been waiting at the counter for a day."""
    now = now or timezone.now()
    return _pickup_alerts(reads.waiting_items(now), "waiting", "pickup_pending", now)


def pickup_expiry(now=None) -> dict:
    """Daily: pick-up date within two days (a warning), or passed (the item is closed as expired, with a notice)."""
    now = now or timezone.now()
    warned = _pickup_alerts(reads.expiring_items(now), "expiring", "pickup_expiry", now)
    items = list(reads.expired_items(now))
    off = reads.users_who_turned_off("pickup_expiry", {i.order.user_id for i in items})
    languages, closed = _languages(), 0
    for item in items:
        with transaction.atomic():
            changed = OrderItem.objects.filter(pk=item.pk, status="pickup_ready").update(
                status="expired", updated_at=now
            )  # only the run that really closes it tells the customer
            if not changed:
                continue
            closed += 1
            if item.order.user_id not in off:
                _write(
                    user_id=item.order.user_id, country_id=item.order.country_id, kind="order_status",
                    type_id=item.order_id, texts=_item_texts("expired", item), now=now, languages=languages,
                )  # fmt: skip
    return {"warned": warned["told"], "closed as expired": closed}


def low_stock(now=None) -> dict:
    """Daily: the vendor is told when a product's stock is at or under its minimum."""
    now = now or timezone.now()
    products = list(reads.low_stock_products())
    owners = set(User.objects.filter(pk__in={p.created_by for p in products}).values_list("pk", flat=True))
    names: dict[tuple[int, str], str] = {}
    fallback: dict[int, str] = {}
    descriptions = ProductDescription.objects.filter(product_id__in=[p.pk for p in products]).select_related("language")
    for row in descriptions.order_by("id"):
        if row.product_name:
            names[(row.product_id, row.language.language_code)] = row.product_name
            fallback.setdefault(row.product_id, row.product_name)
    languages, told = _languages(), 0
    for product in products:
        if product.created_by not in owners:
            continue
        texts = {
            lang: (title, body.format(name=names.get((product.pk, lang)) or fallback.get(product.pk) or product.pk))
            for lang, (title, body) in TEXT["low_stock"].items()
        }
        told += _write(
            user_id=product.created_by, country_id=product.country_id, kind="product_threshold", type_id=product.pk,
            texts=texts, now=now, languages=languages, repeat_after=LOW_STOCK_REPEAT,
        )  # fmt: skip
    return {"products at the minimum": len(products), "vendors told": told}


def announcements(now=None) -> dict:
    """Daily: the users who tagged a store are told once about each announcement of that store that is running."""
    now = now or timezone.now()
    languages, seen, told, running = _languages(), set(), 0, 0
    for first in reads.running_announcements(now):
        key = (first.vendor_id, first.store_id, first.announce_at, first.expire_at)
        if first.store_id is None or key in seen:
            continue
        seen.add(key)
        running += 1
        rows = {r.language.language_code: r for r in reads.announcement_siblings(first)}
        texts = {code: (r.title, r.description) for code, r in rows.items() if code in LANGUAGES}
        if not texts:
            continue
        type_id = min(r.pk for r in rows.values())  # one id for the announcement, whatever the language
        users = reads.followers_of(first.store_id)
        off = reads.users_who_turned_off("tagged_stores", set(users))
        for user_id in users:
            if user_id not in off:
                told += _write(
                    user_id=user_id, country_id=first.store.country_id, kind="announcement", type_id=type_id,
                    texts=texts, now=now, languages=languages,
                )  # fmt: skip
    return {"announcements running": running, "notifications told": told}


def delete_older(now=None) -> dict:
    """Daily: notifications older than the user's own "delete after" period (7 days when none) are marked deleted."""
    now = now or timezone.now()
    groups, chosen = reads.retention_groups()
    marked = 0
    for days, users in groups.items():
        marked += reads.old_notifications(before=now - timedelta(days=days), users=users).update(
            is_deleted=True, updated_at=now
        )
    marked += reads.old_notifications(before=now - timedelta(days=reads.DEFAULT_KEEP_DAYS), except_users=chosen).update(
        is_deleted=True, updated_at=now
    )
    return {"notifications deleted": marked}
