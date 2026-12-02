"""The daily recurring-order job (Laravel `cron:recurring-order-reminder` + `RecurringOrderService::syncFromStripe`).

1. Sync: a membership order item whose next billing date is unknown or already past asks the payment provider for the
   real next date (or learns the subscription is gone and closes the item). Only those rows call the provider, so the
   calls per day stay about the number of renewals per day.
2. Remind: the customer is mailed once for each coming date, five days ahead.

Differences from Laravel: the language of the mail is the customer's own (Laravel: English only); a reminder is
recorded only after the mail was accepted, so a mail that failed is tried again tomorrow."""

import logging
from datetime import datetime, timedelta
from datetime import timezone as tz

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import UserSetting
from apps.catalog.models import ProductDescription
from apps.locations.models import Language
from apps.payments.payment_gateway import GatewayError, get_gateway

from . import recurring_mail
from .models import OrderItem

log = logging.getLogger(__name__)
REMINDER_DAYS_BEFORE = 5
CHUNK = 100


def recurrence_days(item: OrderItem) -> int:
    """How many days one cycle lasts, from the details stored with the item (0 when unknown)."""
    import json

    try:
        details = json.loads(item.recurring_details or "")
    except ValueError:
        return 0
    try:
        return int(details.get("recurrence_days") or 0) if isinstance(details, dict) else 0
    except (TypeError, ValueError):
        return 0


def _memberships():
    return OrderItem.objects.filter(is_recurring=True, subscription_status="active").exclude(
        Q(stripe_subscription_id__isnull=True) | Q(stripe_subscription_id="")
    )


def sync_billing_dates(gateway, now) -> dict:
    synced = closed = failed = 0
    due = _memberships().filter(Q(next_billing_date__isnull=True) | Q(next_billing_date__lte=now))
    for item in due.order_by("pk").iterator(chunk_size=CHUNK):
        try:
            found = gateway.read_subscription(item.stripe_subscription_id)
        except GatewayError:
            failed += 1  # the provider is down: leave the row, tomorrow tries again
            log.warning("recurring order %s: the subscription could not be read", item.pk)
            continue
        if found is None or found["status"] in ("canceled", "incomplete_expired"):
            item.subscription_status, item.subscription_cancelled_at, item.next_billing_date = "cancelled", now, None
            closed += 1
        else:
            ts = found.get("next_billing_ts")
            item.next_billing_date = datetime.fromtimestamp(ts, tz=tz.utc) if ts else None
            synced += 1
        item.save(update_fields=["subscription_status", "subscription_cancelled_at", "next_billing_date"])
    return {"synced": synced, "closed": closed, "provider unreachable": failed}


def _language_code(user_ids: set[int]) -> dict[int, str]:
    codes = dict(Language.objects.values_list("pk", "language_code"))
    chosen = dict(UserSetting.objects.filter(user_id__in=user_ids).values_list("user_id", "default_language"))
    return {uid: ("es" if codes.get(chosen.get(uid)) == "es" else "en") for uid in user_ids}


def send_reminders(now) -> dict:
    last_day = (now + timedelta(days=REMINDER_DAYS_BEFORE)).replace(hour=23, minute=59, second=59)
    coming = (
        _memberships()
        .filter(next_billing_date__gte=now, next_billing_date__lte=last_day)
        .exclude(order__user__email__isnull=True)
        .exclude(order__user__email="")
        .select_related("order__user")
        .order_by("pk")
    )
    sent = skipped = failed = 0
    for item in coming.iterator(chunk_size=CHUNK):
        date = item.next_billing_date.date()
        if item.reminder_sent_for == date or recurrence_days(item) <= 1:
            skipped += 1  # told already for this date, or a daily order (a reminder every day would be noise)
            continue
        user = item.order.user
        language = _language_code({user.pk})[user.pk]
        names = dict(
            ProductDescription.objects.filter(product_id=item.product_id).values_list(
                "language__language_code", "product_name"
            )
        )
        try:
            import json

            frequency = (json.loads(item.recurring_details or "{}") or {}).get("recurrence_title")
        except (ValueError, AttributeError):
            frequency = None
        try:
            recurring_mail.send_reminder(
                to=user.email, language=language, name=user.first_name, product=names.get(language) or names.get("en"),
                quantity=item.quantity, frequency=frequency, code=item.custom_order_item_id or str(item.pk),
                date_text=item.next_billing_date.strftime("%d %b %Y"), manage_url=settings.RECURRING_MANAGE_URL,
            )  # fmt: skip
        except Exception:  # noqa: BLE001 - one bad address must not stop the others
            failed += 1
            log.warning("recurring order %s: the reminder mail failed", item.pk, exc_info=True)
            continue
        OrderItem.objects.filter(pk=item.pk).update(reminder_sent_for=date)
        sent += 1
    return {"reminders sent": sent, "not needed": skipped, "mail failed": failed}


def run(now=None, gateway=None) -> dict:
    now = now or timezone.now()
    try:
        gateway = gateway or get_gateway()
        synced = sync_billing_dates(gateway, now)
    except GatewayError:
        synced = {"synced": 0, "closed": 0, "provider unreachable": "all (payments not set up)"}
        log.warning("recurring orders: the payment provider is not set up, dates were not synced")
    return {**synced, **send_reminders(now)}
