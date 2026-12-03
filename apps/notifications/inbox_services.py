"""Writes of the shopper's notification inbox (storefront Phase 5, Laravel `notification/update`).

Laravel deleted ANY notification by its id and, when the id matched nothing, silently marked everything as read.
Here only the shopper's own notifications can be deleted, an unknown id is an error, and "mark all read" is a separate,
explicit choice."""

from django.utils import timezone

from . import inbox_selectors as reads
from .models import Notification


class InboxError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def delete(user, notification_id: int) -> None:
    """Hides the notification. Its copy in the other language goes too, so a change of language does not bring it back
    (the row is only marked, so the scheduled jobs still know it was told)."""
    found = reads.own_notification(user, notification_id)
    if found is None:
        raise InboxError("Notification not found")
    Notification.objects.filter(
        user=user, type=found.type, type_id=found.type_id, created_at=found.created_at, is_deleted=False
    ).update(is_deleted=True, updated_at=timezone.now())


def mark_all_read(user) -> int:
    """Marks every unread notification of the shopper (both languages) as read; returns how many changed."""
    return Notification.objects.filter(user=user, read=False).update(read=True, updated_at=timezone.now())
