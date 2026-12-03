"""Storefront Phase 5, memberships: skip the next order, cancel, change cycle / quantity / card. Own items only."""

import json
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.orders import membership_services as service
from apps.orders.models import OrderItem
from apps.orders.tests.test_customer_orders import place
from apps.payments.tests.fakes import FakeGateway
from apps.promotions.models import Recurrence
from apps.shopping.tests.conftest import call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db
GUEST = APIClient()
NEXT = timezone.now() + timedelta(days=10)


@pytest.fixture(autouse=True)
def fake_gateway(settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.customers = {"cus_me": [{"id": "pm_mine", "last4": "4242"}], "cus_other": [{"id": "pm_theirs"}]}
    FakeGateway.owners = {}
    FakeGateway.subscriptions = {"sub_1": {"status": "active", "next_billing_ts": int(NEXT.timestamp())}}
    FakeGateway.delayed = []
    FakeGateway.cancelled = []
    FakeGateway.changed = []


def membership(world, seller, shop, *, days=30, email="me@example.com", **fields):
    me = make_user(email, stripe_customer_id="cus_me")
    _, item = place(
        me,
        make_product(world, seller, shop, name="Coffee"),
        recurring={"recurrence_days": days, "recurrence_title": "Monthly"},
    )
    OrderItem.objects.filter(pk=item.pk).update(**fields)
    item.refresh_from_db()
    return me, item


def test_membership_calls_need_a_signed_in_shopper(world):
    for url in ("recurring-order/skip-next", "recurring-order/cancel", "update-membership-subscription"):
        assert call(GUEST, "post", url, {}).status_code == 401, url


# ------------------------------------------------------------------------------------------------------- skip next
def test_skip_next_moves_the_date_one_cycle_and_asks_the_provider(world, seller, shop):
    me, item = membership(world, seller, shop, days=30, reminder_sent_for=timezone.now().date())
    body = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert body["status"] is True and body["message"] == "Next order skipped successfully."
    item.refresh_from_db()
    assert body["data"]["order_item_id"] == item.pk
    assert body["data"]["next_billing_date"] == item.next_billing_date.strftime("%Y-%m-%d %H:%M:%S")
    assert item.next_billing_date > NEXT + timedelta(days=27)
    assert item.skipped_billing_date == item.next_billing_date and item.reminder_sent_for is None
    assert FakeGateway.delayed == [("sub_1", int(item.next_billing_date.timestamp()))]
    again = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert again["status"] is True  # the provider now shows the moved date only after a sync: simulate it
    FakeGateway.subscriptions["sub_1"]["next_billing_ts"] = int(item.skipped_billing_date.timestamp())
    twice = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert twice["message"] == "Next order is already skipped."


def test_a_daily_order_cannot_be_skipped(world, seller, shop):
    me, item = membership(world, seller, shop, days=1)
    body = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert body["status"] is False and body["message"] == "Daily recurring orders cannot be skipped."
    assert FakeGateway.delayed == []


def test_skip_needs_a_known_future_date(world, seller, shop):
    me, item = membership(world, seller, shop)
    FakeGateway.subscriptions["sub_1"]["next_billing_ts"] = None
    body = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert body["message"] == "Next order date is not available."
    FakeGateway.subscriptions["sub_1"]["next_billing_ts"] = int((timezone.now() - timedelta(days=1)).timestamp())
    assert (
        call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()["status"] is False
    )


def test_a_subscription_that_is_gone_closes_the_item(world, seller, shop):
    me, item = membership(world, seller, shop)
    FakeGateway.subscriptions["sub_1"] = None
    body = call(signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk}).json()
    assert body["message"] == "This recurring order is already cancelled."
    item.refresh_from_db()
    assert item.subscription_status == "cancelled" and item.next_billing_date is None


def test_the_month_end_does_not_overflow():
    from datetime import datetime
    from datetime import timezone as tz

    jan31 = datetime(2026, 1, 31, 10, tzinfo=tz.utc)
    assert service.add_one_cycle(jan31, 30) == datetime(2026, 2, 28, 10, tzinfo=tz.utc)
    assert service.add_one_cycle(jan31, 365) == datetime(2027, 1, 31, 10, tzinfo=tz.utc)
    assert service.add_one_cycle(jan31, 14) == datetime(2026, 2, 14, 10, tzinfo=tz.utc)


# --------------------------------------------------------------------------------------------------------- cancel
def test_cancel_ends_the_subscription_and_closes_the_item(world, seller, shop):
    me, item = membership(world, seller, shop, next_billing_date=NEXT)
    body = call(signed_in(me), "post", "recurring-order/cancel", {"order_item_id": item.pk}).json()
    assert body["status"] is True and body["message"] == "Recurring order cancelled successfully."
    assert body["data"] == {"order_item_id": item.pk, "subscription_status": "cancelled"}
    item.refresh_from_db()
    assert item.subscription_status == "cancelled" and item.next_billing_date is None
    assert item.subscription_cancelled_at is not None and FakeGateway.cancelled == ["sub_1"]
    again = call(signed_in(me), "post", "recurring-order/cancel", {"order_item_id": item.pk}).json()
    assert again["message"] == "This recurring order is already cancelled."
    assert FakeGateway.cancelled == ["sub_1"]  # not asked twice


def test_cancel_does_not_call_the_provider_for_a_subscription_that_is_already_dead(world, seller, shop):
    me, item = membership(world, seller, shop)
    FakeGateway.subscriptions["sub_1"] = {"status": "canceled", "next_billing_ts": None}
    assert call(signed_in(me), "post", "recurring-order/cancel", {"order_item_id": item.pk}).json()["status"] is True
    assert FakeGateway.cancelled == []
    item.refresh_from_db()
    assert item.subscription_status == "cancelled"


def test_a_provider_failure_leaves_the_item_untouched(world, seller, shop):
    me, item = membership(world, seller, shop, stripe_subscription_id="boom")
    for url in ("recurring-order/cancel", "recurring-order/skip-next"):
        body = call(signed_in(me), "post", url, {"order_item_id": item.pk}).json()
        assert body["status"] is False and "payment service" in body["message"]
    item.refresh_from_db()
    assert item.subscription_status == "active"


def test_only_the_owner_can_manage_an_item_and_ids_are_checked(world, seller, shop):
    me, item = membership(world, seller, shop)
    stranger = signed_in(make_user("s@example.com"))
    for url in ("recurring-order/skip-next", "recurring-order/cancel"):
        body = call(stranger, "post", url, {"order_item_id": item.pk}).json()
        assert body["status"] is False and body["message"] == "Recurring order not found."
        assert call(signed_in(me), "post", url, {}).json()["message"] == "The order item id field is required."
        assert call(signed_in(me), "post", url, {"order_item_id": "x"}).json()["message"] == (
            "The order item id must be an integer."
        )
    plain_me = make_user("p@example.com")
    _, plain = place(plain_me, make_product(world, seller, shop, name="Tea"))  # not a membership
    body = call(signed_in(plain_me), "post", "recurring-order/cancel", {"order_item_id": plain.pk}).json()
    assert body["message"] == "Recurring order not found."
    item.refresh_from_db()
    assert item.subscription_status == "active" and FakeGateway.cancelled == []


def test_messages_come_in_spanish(world, seller, shop):
    me, item = membership(world, seller, shop, days=1)
    body = call(
        signed_in(me), "post", "recurring-order/skip-next", {"order_item_id": item.pk, "language_code": "es"}
    ).json()
    assert body["message"] == "Los pedidos recurrentes diarios no se pueden omitir."


# ----------------------------------------------------------------------------------------- update-membership-subscription
def update(client, item, **fields):
    return call(
        client,
        "post",
        "update-membership-subscription",
        {"order_item_id": item.pk, "recurrence_id": fields.pop("recurrence_id"), "payment_method": "pm_mine", **fields},
    ).json()


def test_change_cycle_quantity_and_card(world, seller, shop):
    me, item = membership(world, seller, shop, days=30)
    weekly = Recurrence.objects.create(title="Every 2 weeks", days=14)
    body = update(signed_in(me), item, recurrence_id=weekly.pk, quantity=4)
    assert body == {"status": True, "message": "Membership subscription updated successfully.", "code": 200}
    assert FakeGateway.changed == [
        {
            "subscription": "sub_1",
            "payment_method_id": "pm_mine",
            "interval": "week",
            "count": 2,
            "nickname": "Membership - Every 2 weeks",
            "old_quantity": 2,
            "new_quantity": 4,
        }
    ]
    item.refresh_from_db()
    details = json.loads(item.recurring_details)
    assert (details["recurrence_id"], details["recurrence_days"], details["recurrence_title"]) == (
        weekly.pk,
        14,
        "Every 2 weeks",
    )
    assert details["recurrence_title"] == "Every 2 weeks" and item.quantity == 4
    assert item.next_billing_date is not None and item.reminder_sent_for is None


def test_the_card_may_come_as_payment_method_id_and_the_quantity_is_optional(world, seller, shop):
    me, item = membership(world, seller, shop)
    recurrence = Recurrence.objects.create(title="Yearly", days=365)
    body = call(
        signed_in(me),
        "post",
        "update-membership-subscription",
        {"order_item_id": item.pk, "recurrence_id": recurrence.pk, "payment_method_id": "pm_mine"},
    ).json()
    assert body["status"] is True
    assert FakeGateway.changed[0]["interval"] == "year" and FakeGateway.changed[0]["new_quantity"] == 2


def test_someone_elses_card_is_refused(world, seller, shop):
    me, item = membership(world, seller, shop)
    recurrence = Recurrence.objects.create(title="Monthly", days=30)
    body = call(
        signed_in(me),
        "post",
        "update-membership-subscription",
        {"order_item_id": item.pk, "recurrence_id": recurrence.pk, "payment_method": "pm_theirs"},
    ).json()
    assert body["status"] is False and body["message"] == "Payment method does not belong to this user."
    unknown = call(
        signed_in(me),
        "post",
        "update-membership-subscription",
        {"order_item_id": item.pk, "recurrence_id": recurrence.pk, "payment_method": "pm_nobody"},
    ).json()
    assert unknown["message"] == "Payment method does not belong to this user."
    assert FakeGateway.changed == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"quantity": 0}, "The quantity must be at least 1."),
        ({"quantity": "x"}, "The quantity must be at least 1."),
        ({"quantity": 1001}, "The quantity must be between 1 and 1000."),
        ({"recurrence_id": 999999}, "Invalid recurrence."),
        ({"recurrence_id": "x"}, "The recurrence id must be an integer."),
        ({"payment_method": ""}, "The payment method field is required."),
        ({"order_item_id": 999999}, "Recurring order not found."),
    ],
)
def test_bad_input_is_refused(world, seller, shop, change, message):
    me, item = membership(world, seller, shop)
    recurrence = Recurrence.objects.create(title="Monthly", days=30)
    payload = {"order_item_id": item.pk, "recurrence_id": recurrence.pk, "payment_method": "pm_mine", **change}
    body = call(signed_in(me), "post", "update-membership-subscription", payload).json()
    assert body["status"] is False and body["message"] == message
    assert FakeGateway.changed == []


def test_a_recurrence_with_an_impossible_length_is_refused(world, seller, shop):
    me, item = membership(world, seller, shop)
    broken = Recurrence.objects.create(title="Never", days=0)
    assert update(signed_in(me), item, recurrence_id=broken.pk)["message"] == "Invalid recurrence."
    odd = Recurrence.objects.create(title="Every 10 days", days=10)
    assert update(signed_in(me), item, recurrence_id=odd.pk)["status"] is True
    assert (FakeGateway.changed[0]["interval"], FakeGateway.changed[0]["count"]) == ("day", 10)


def test_changing_a_membership_that_is_gone_closes_it_and_a_stranger_cannot_change_it(world, seller, shop):
    me, item = membership(world, seller, shop)
    recurrence = Recurrence.objects.create(title="Monthly", days=30)
    assert update(signed_in(make_user("s@example.com")), item, recurrence_id=recurrence.pk)["message"] == (
        "Recurring order not found."
    )
    FakeGateway.subscriptions["sub_1"] = None
    body = update(signed_in(me), item, recurrence_id=recurrence.pk)
    assert body["message"] == "This recurring order is already cancelled."
    item.refresh_from_db()
    assert item.subscription_status == "cancelled"


def test_an_item_without_a_subscription_cannot_be_changed(world, seller, shop):
    me, item = membership(world, seller, shop, stripe_subscription_id=None)
    recurrence = Recurrence.objects.create(title="Monthly", days=30)
    assert update(signed_in(me), item, recurrence_id=recurrence.pk)["message"] == (
        "No active membership subscription found for this item."
    )
