"""Reads of the shopper's notification inbox (storefront Phase 5, Laravel `notification/list`)."""

import re
from datetime import datetime, timedelta

from django.utils import timezone

from .models import Notification

DEFAULT_WINDOW = timedelta(days=183)  # Laravel: "6 months"
MAX_WINDOW_DAYS = 365 * 5
_WINDOW = re.compile(r"^\s*(\d{1,4})\s*(day|week|month|year)s?\s*$", re.IGNORECASE)
_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


def window_of(raw) -> timedelta:
    """`sortby` such as "7 days", "2 weeks", "6 months": how far back to look. Anything else is the default.

    Laravel put a date made from this text into the SQL; here it is parsed first and bounded."""
    found = _WINDOW.match(str(raw or ""))
    if not found:
        return DEFAULT_WINDOW
    days = int(found.group(1)) * _DAYS[found.group(2).lower()]
    return timedelta(days=min(max(days, 1), MAX_WINDOW_DAYS))


def _mine(user, language_id: int):
    return Notification.objects.filter(user=user, language_id=language_id, is_deleted=False)


def _date_text(value: datetime | None) -> str | None:
    """Laravel: `d M Y \\a\\t h:i A`."""
    return value.strftime("%d %b %Y at %I:%M %p") if value else None


def inbox(user, *, language_id: int, window: timedelta, per_page: int, offset: int) -> tuple[list[dict], int]:
    """The shopper's notifications in their language, newest first, within the window. (rows, total in window)."""
    rows = _mine(user, language_id).filter(created_at__gte=timezone.now() - window)
    total = rows.count()
    out = [
        {
            "id": n.pk,
            "user_id": n.user_id,
            "language_id": n.language_id,
            "country_id": n.country_id,
            "type": n.type,
            "type_id": n.type_id,
            "title": n.title,
            "data": n.data,
            "read": int(n.read),
            "is_deleted": int(n.is_deleted),
            "created_at": n.created_at.strftime("%Y-%m-%d %H:%M:%S") if n.created_at else None,
            "updated_at": n.updated_at.strftime("%Y-%m-%d %H:%M:%S") if n.updated_at else None,
            "date": _date_text(n.created_at),
        }
        for n in rows.order_by("-id")[offset : offset + per_page]
    ]
    return out, total


def unread_count(user, language_id: int) -> int:
    return _mine(user, language_id).filter(read=False).count()


def own_notification(user, notification_id: int) -> Notification | None:
    return Notification.objects.filter(pk=notification_id, user=user, is_deleted=False).first()
