"""What the scheduled notification jobs look at (reads only). Laravel kept these queries inside
`NotificationController`, next to the code that wrote the rows, and several of them were wrong:

- "pick up expiring" matched every order whose expiry date was TODAY OR LATER, and then set it to `expired`: a freshly
  ready order was told "about to expire" and closed at once. Here "about to expire" is the next two days and nothing
  changes, "expired" is a date in the past;
- "pick up expired" compared a date-time with today's date for equality, so it matched almost nothing;
- "pick up pending" matched what became ready in the LAST day, not what has been waiting for a day;
- "new announcement" matched announcements that start today or LATER, not the ones running now;
- the product join repeated a product for each language it was described in, so a vendor got every alert twice.
"""

import re
from datetime import datetime, timedelta

from django.db.models import F, QuerySet

from apps.accounts.models import UserSetting
from apps.catalog.models import Product
from apps.cms.models import Announcement
from apps.orders.models import OrderItem
from apps.vendors.models import TaggedStore

from .models import Notification

DEFAULT_KEEP_DAYS = 7  # Laravel: a user without a setting keeps notifications for 7 days
_PERIOD = re.compile(r"^\s*(\d{1,4})\s*(day|week|month|year)s?\s*$", re.IGNORECASE)
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
READY_LOOK_BACK = timedelta(hours=24)  # a missed hourly run is caught by the next ones; the dedupe stops repeats
WAITING_AFTER = timedelta(days=1)
WAITING_LOOK_BACK = timedelta(days=30)  # older ones are the old data of the migration, not news
EXPIRING_WITHIN = timedelta(days=2)


def keep_days(text: str | None) -> int:
    """'7 days', '2 weeks', '1 month' as a number of days; anything else is the default."""
    found = _PERIOD.match(text or "")
    return int(found.group(1)) * _UNIT_DAYS[found.group(2).lower()] if found else DEFAULT_KEEP_DAYS


def retention_groups() -> tuple[dict[int, list[int]], list[int]]:
    """({days: [user ids]} for the users who chose a period, [ids of those users])."""
    groups: dict[int, list[int]] = {}
    chosen: list[int] = []
    rows = UserSetting.objects.filter(user__isnull=False).exclude(delete_after__isnull=True).exclude(delete_after="")
    for user_id, text in rows.values_list("user_id", "delete_after"):
        groups.setdefault(keep_days(text), []).append(user_id)
        chosen.append(user_id)
    return groups, chosen


def old_notifications(*, before: datetime, users: list[int] | None = None, except_users: list[int] | None = None):
    qs = Notification.objects.filter(is_deleted=False, created_at__lt=before)
    if users is not None:
        qs = qs.filter(user_id__in=users)
    if except_users:
        qs = qs.exclude(user_id__in=except_users)
    return qs


def users_who_turned_off(flag: str, user_ids: set[int]) -> set[int]:
    """Of these users, the ones whose notification settings switch `flag` (e.g. 'pickup_ready') off."""
    return set(UserSetting.objects.filter(user_id__in=user_ids, **{flag: False}).values_list("user_id", flat=True))


def pickup_items() -> QuerySet:
    """Items of self pickup orders that are waiting at the counter (status pickup_ready)."""
    return OrderItem.objects.filter(
        order__is_self_pickup=1, order__is_deleted=False, status="pickup_ready"
    ).select_related("order", "product")


def ready_items(now: datetime) -> QuerySet:
    return pickup_items().filter(pickupReadyDate__gte=now - READY_LOOK_BACK)


def waiting_items(now: datetime) -> QuerySet:
    return pickup_items().filter(pickupReadyDate__lte=now - WAITING_AFTER, pickupReadyDate__gte=now - WAITING_LOOK_BACK)


def expiring_items(now: datetime) -> QuerySet:
    return pickup_items().filter(pickupExpiryDate__gt=now, pickupExpiryDate__lte=now + EXPIRING_WITHIN)


def expired_items(now: datetime) -> QuerySet:
    return pickup_items().filter(pickupExpiryDate__lte=now)


def low_stock_products() -> QuerySet:
    """Products whose stock (`total_quantity`) is at or under their minimum (`quantity`), one row each."""
    return Product.objects.filter(
        is_deleted=False, status=True, total_quantity__isnull=False, total_quantity__lte=F("quantity")
    )


def running_announcements(now: datetime) -> QuerySet:
    return Announcement.objects.filter(announce_at__lte=now, expire_at__gt=now).select_related("store", "language")


def announcement_siblings(announcement: Announcement) -> QuerySet:
    """The same announcement written in each language (the admin saves one row per language)."""
    return Announcement.objects.filter(
        vendor_id=announcement.vendor_id,
        store_id=announcement.store_id,
        announce_at=announcement.announce_at,
        expire_at=announcement.expire_at,
    ).select_related("language")


def followers_of(store_id: int) -> list[int]:
    """Users who tagged the store and want its announcements."""
    return list(
        TaggedStore.objects.filter(store_id=store_id, receive_notification=1, is_deleted=0)
        .values_list("user_id", flat=True)
        .distinct()
    )
