"""Storefront Phase 5, the notification inbox: own notifications only, bounded input, both languages kept in step."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.notifications import inbox_selectors as reads
from apps.notifications.models import Notification
from apps.shopping.tests.conftest import call, make_user, signed_in

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def tell(user, *, title="Order packed", ago=timedelta(hours=1), kind="order_status", type_id=1, **fields):
    """One notification in English and its Spanish copy, as the jobs write them."""
    when = timezone.now() - ago
    rows = []
    for language_id, text in ((1, title), (2, f"{title} (es)")):
        rows.append(
            Notification.objects.create(
                user=user, language_id=language_id, country_id=1, type=kind, type_id=type_id,
                title=text, data=f"{text} body", created_at=when, updated_at=when, **fields,
            )
        )  # fmt: skip
    return rows


def test_inbox_calls_need_a_signed_in_shopper(world):
    for method, url in (("get", "notification/list"), ("get", "get-notifications"), ("post", "notification/update")):
        assert call(GUEST, method, url, {}).status_code == 401, url


def test_the_list_shows_own_notifications_in_the_shopper_language_newest_first(world):
    me, other = make_user("me@example.com"), make_user("o@example.com")
    tell(me, title="First", ago=timedelta(hours=3), type_id=1)
    tell(me, title="Second", ago=timedelta(hours=2), type_id=2)
    tell(me, title="Hidden", type_id=3, is_deleted=True)
    tell(other, title="Theirs")
    body = call(signed_in(me), "get", "notification/list").json()
    assert body["status"] is True and body["paginate"] == {"total_records": 2, "current_page_records": 2}
    assert [n["title"] for n in body["data"]] == ["Second", "First"] and body["unread_count"] == 2
    first = body["data"][0]
    assert first["data"] == "Second body" and first["read"] == 0 and first["date"].count(" at ") == 1
    spanish = call(signed_in(me), "get", "notification/list", {"language_code": "es"}).json()
    assert [n["title"] for n in spanish["data"]] == ["Second (es)", "First (es)"]
    alias = call(signed_in(me), "get", "get-notifications").json()  # the name the storefront calls
    assert alias["data"] == body["data"]


def test_the_list_is_paged_and_limited_to_the_window(world):
    me = make_user()
    for index in range(3):
        tell(me, title=f"N{index}", ago=timedelta(hours=index + 1), type_id=index)
    tell(me, title="Ancient", ago=timedelta(days=400), type_id=9)
    page = call(signed_in(me), "get", "notification/list", {"limit": 2, "page": 2}).json()
    assert page["paginate"] == {
        "total_records": 3,
        "current_page_records": 1,
    }  # the 400 day old one is outside 6 months
    week = call(signed_in(me), "get", "notification/list", {"sortby": "2 days"}).json()
    assert week["paginate"]["total_records"] == 3
    wide = call(signed_in(me), "get", "notification/list", {"sortby": "2 years"}).json()
    assert wide["paginate"]["total_records"] == 4
    huge = call(signed_in(me), "get", "notification/list", {"limit": 100000, "page": "x"}).json()
    assert huge["status"] is True and len(huge["data"]) == 3


def test_the_window_text_is_parsed_not_trusted():
    assert reads.window_of("7 days") == timedelta(days=7)
    assert reads.window_of("2 weeks") == timedelta(days=14)
    assert reads.window_of("1 year") == timedelta(days=365)
    assert reads.window_of(None) == reads.DEFAULT_WINDOW
    assert reads.window_of("6 months'; DROP TABLE notifications;--") == reads.DEFAULT_WINDOW
    assert reads.window_of("9999 years") == timedelta(days=365 * 5)
    assert reads.window_of("0 days") == timedelta(days=1)


def test_delete_hides_the_notification_in_both_languages_and_keeps_the_row(world):
    me = make_user()
    english, spanish = tell(me, title="Keep me", type_id=1)
    tell(me, title="Other", type_id=2)
    body = call(
        signed_in(me), "post", "notification/update", {"is_deleted": True, "notification_id": english.pk}
    ).json()
    assert body == {"status": True, "message": "Notification deleted Successfully", "code": 200}
    english.refresh_from_db()
    spanish.refresh_from_db()
    assert english.is_deleted and spanish.is_deleted  # the row stays: the jobs still know it was told
    assert Notification.objects.filter(user=me, is_deleted=False).count() == 2
    assert call(signed_in(me), "get", "notification/list").json()["paginate"]["total_records"] == 1


def test_a_notification_of_somebody_else_cannot_be_deleted(world):
    me, other = make_user("me@example.com"), make_user("o@example.com")
    theirs, _ = tell(other)
    body = call(signed_in(me), "post", "notification/update", {"is_deleted": True, "notification_id": theirs.pk}).json()
    assert body["status"] is False and body["message"] == "Notification not found"
    theirs.refresh_from_db()
    assert theirs.is_deleted is False
    # an unknown id is an error, it no longer marks everything as read
    tell(me)
    unknown = call(signed_in(me), "post", "notification/update", {"is_deleted": True, "notification_id": 999999}).json()
    assert unknown["status"] is False
    assert Notification.objects.filter(user=me, read=True).count() == 0


def test_not_deleting_marks_all_own_notifications_read(world):
    me, other = make_user("me@example.com"), make_user("o@example.com")
    tell(me, type_id=1)
    tell(me, type_id=2)
    tell(other)
    body = call(signed_in(me), "post", "notification/update", {"is_deleted": False}).json()
    assert body == {"status": True, "message": "Notifications updated Successfully", "code": 200}
    assert Notification.objects.filter(user=me, read=False).count() == 0
    assert Notification.objects.filter(user=other, read=False).count() == 2
    assert call(signed_in(me), "get", "notification/list").json()["unread_count"] == 0
    assert call(signed_in(me), "post", "notification/update", {"is_deleted": "false"}).json()["status"] is True


def test_update_checks_its_input_and_speaks_spanish(world):
    me = signed_in(make_user())
    assert call(me, "post", "notification/update", {}).json()["message"] == "The is deleted field is required."
    assert call(me, "post", "notification/update", {"is_deleted": True}).json()["message"] == (
        "The notification id field is required."
    )
    es = call(me, "post", "notification/update", {"is_deleted": True, "notification_id": "x", "language_code": "es"})
    assert es.json()["message"] == "Notificación no encontrada"
    done = call(me, "post", "notification/update", {"is_deleted": False, "language_code": "es"}).json()
    assert done["message"] == "Notificaciones actualizadas con éxito"
