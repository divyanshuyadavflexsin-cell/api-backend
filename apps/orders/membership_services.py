"""The shopper manages a membership (recurring order): skip the next one, cancel, or change the cycle / quantity / card
(Laravel `RecurringOrderController` and `SubscriptionPlan::updateMembershipSubscription`; storefront Phase 5).

Differences from Laravel, on purpose:
- the card of `update-membership-subscription` must be the shopper's own (Laravel set any card id on the subscription);
- the cycle length and the quantity are checked (a recurrence of 0 days or a quantity of a million was accepted);
- two skips at once cannot both pass: the item row is locked while the payment provider is asked;
- a subscription that is gone at the provider closes the item here too, and the shopper is told so.
"""

import calendar
import json
from datetime import datetime, timedelta
from datetime import timezone as tz

from django.db import transaction
from django.utils import timezone

from apps.payments.payment_gateway import get_gateway
from apps.promotions.models import Recurrence

from .models import OrderItem

DEAD = ("canceled", "incomplete_expired")
MAX_QUANTITY = 1000
# Recurrence days -> (provider interval, interval count): the same map the checkout used to start the membership.
INTERVALS = {
    1: ("day", 1),
    7: ("week", 1),
    14: ("week", 2),
    30: ("month", 1),
    60: ("month", 2),
    90: ("month", 3),
    120: ("month", 4),
    182: ("month", 6),
    365: ("year", 1),
}
MONTHS = {30: 1, 60: 2, 90: 3, 120: 4, 182: 6, 365: 12}


class MembershipError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def interval_of(days: int) -> tuple[str, int]:
    if days in INTERVALS:
        return INTERVALS[days]
    if 1 <= days <= 365:
        return "day", days
    raise MembershipError("Invalid recurrence.")


def recurrence_days(item: OrderItem) -> int:
    try:
        details = json.loads(item.recurring_details or "")
        return int(details.get("recurrence_days") or 0) if isinstance(details, dict) else 0
    except (ValueError, TypeError, AttributeError):
        return 0


def add_one_cycle(date: datetime, days: int) -> datetime:
    """One cycle after `date`: whole months (never overflowing into the next month) or days."""
    months = MONTHS.get(days)
    if months is None:
        return date + timedelta(days=max(1, days))
    month_index = date.month - 1 + months
    year, month = date.year + month_index // 12, month_index % 12 + 1
    return date.replace(year=year, month=month, day=min(date.day, calendar.monthrange(year, month)[1]))


def own_item(user, item_id: int, *, lock: bool = False) -> OrderItem:
    """The shopper's own membership item, or a refusal that looks the same for somebody else's."""
    query = OrderItem.objects.filter(pk=item_id, order__user=user, is_recurring=True)
    item = (query.select_for_update() if lock else query).first()
    if item is None:
        raise MembershipError("Recurring order not found.")
    if item.subscription_status == "cancelled":
        raise MembershipError("This recurring order is already cancelled.")
    return item


class _Gone(Exception):
    """The provider no longer has the subscription. Raised inside a transaction, which is rolled back: the item is
    closed afterwards by `_closing_when_gone`, in a transaction of its own, so the closing is kept."""


def _close(item_id: int) -> None:
    OrderItem.objects.filter(pk=item_id).update(
        subscription_status="cancelled", subscription_cancelled_at=timezone.now(), next_billing_date=None
    )


def _closing_when_gone(item_id: int, work):
    try:
        return work()
    except _Gone:
        _close(item_id)
        raise MembershipError("This recurring order is already cancelled.") from None


def _read(gateway, item: OrderItem) -> dict:
    """The provider's view of the item's subscription."""
    found = gateway.read_subscription(item.stripe_subscription_id) if item.stripe_subscription_id else None
    if found is None or found["status"] in DEAD:
        raise _Gone
    return found


def skip_next(user, item_id: int, gateway=None) -> datetime:
    """Moves the next order of the membership one cycle later; returns the new date."""
    gateway = gateway or get_gateway()
    return _closing_when_gone(item_id, lambda: _skip(user, item_id, gateway))


def _skip(user, item_id: int, gateway) -> datetime:
    with transaction.atomic():
        item = own_item(user, item_id, lock=True)
        days = recurrence_days(item)
        if days <= 1:
            raise MembershipError("Daily recurring orders cannot be skipped.")
        found = _read(gateway, item)
        next_ts = found.get("next_billing_ts")
        if not next_ts or next_ts <= timezone.now().timestamp():
            raise MembershipError("Next order date is not available.")
        if item.skipped_billing_date and int(item.skipped_billing_date.timestamp()) == next_ts:
            raise MembershipError("Next order is already skipped.")
        new_date = add_one_cycle(datetime.fromtimestamp(next_ts, tz=tz.utc), days)
        gateway.delay_subscription(item.stripe_subscription_id, int(new_date.timestamp()))
        item.skipped_billing_date = item.next_billing_date = new_date
        item.reminder_sent_for = None
        item.save(update_fields=["skipped_billing_date", "next_billing_date", "reminder_sent_for"])
    return new_date


def cancel(user, item_id: int, gateway=None) -> None:
    """Ends the membership at the provider (when it still runs there) and closes the item."""
    with transaction.atomic():
        item = own_item(user, item_id, lock=True)
        if item.stripe_subscription_id:
            gateway = gateway or get_gateway()
            found = gateway.read_subscription(item.stripe_subscription_id)
            if found is not None and found["status"] not in DEAD:
                gateway.cancel_subscription(item.stripe_subscription_id)
        _close(item.pk)


def change(user, item_id: int, *, recurrence_id: int, payment_method: str, quantity: int | None, gateway=None) -> None:
    """New cycle, and optionally a new quantity, for a membership, paid with one of the shopper's own cards."""
    if quantity is not None and not 1 <= quantity <= MAX_QUANTITY:
        raise MembershipError("The quantity must be between 1 and 1000.")
    gateway = gateway or get_gateway()
    _closing_when_gone(item_id, lambda: _change(user, item_id, recurrence_id, payment_method, quantity, gateway))


def _change(user, item_id: int, recurrence_id: int, payment_method: str, quantity: int | None, gateway) -> None:
    with transaction.atomic():
        item = own_item(user, item_id, lock=True)
        if not item.stripe_subscription_id:
            raise MembershipError("No active membership subscription found for this item.")
        recurrence = Recurrence.objects.filter(pk=recurrence_id).first()
        if recurrence is None:
            raise MembershipError("Invalid recurrence.")
        interval, count = interval_of(int(recurrence.days))
        card = gateway.find_card(payment_method)
        if card is None or not user.stripe_customer_id or card["customer"] != user.stripe_customer_id:
            raise MembershipError("Payment method does not belong to this user.")
        old_quantity = max(1, int(item.quantity))
        new_quantity = quantity or old_quantity
        before = gateway.change_membership(
            item.stripe_subscription_id,
            payment_method_id=payment_method,
            interval=interval,
            count=count,
            nickname=f"Membership - {recurrence.title}"[:250],
            old_quantity=old_quantity,
            new_quantity=new_quantity,
        )
        if before is None:
            raise _Gone
        try:
            details = json.loads(item.recurring_details or "{}")
        except ValueError:
            details = {}
        details = details if isinstance(details, dict) else {}
        details.update(recurrence_id=recurrence.pk, recurrence_title=recurrence.title, recurrence_days=recurrence.days)
        next_ts = before.get("next_billing_ts")
        item.recurring_details = json.dumps(details, ensure_ascii=False)
        item.quantity = new_quantity
        # An unknown date is read again from the provider by the daily reminder job.
        item.next_billing_date = (
            datetime.fromtimestamp(next_ts, tz=tz.utc) if next_ts and next_ts > timezone.now().timestamp() else None
        )
        item.reminder_sent_for = None
        item.save(update_fields=["recurring_details", "quantity", "next_billing_date", "reminder_sent_for"])
