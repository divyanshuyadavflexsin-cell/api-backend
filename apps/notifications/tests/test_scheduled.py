"""Phase B: the scheduled jobs (Laravel `app/Console/Commands`). Every wrong turn of the Laravel queries is a test."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import User, UserSetting
from apps.cms.models import Announcement
from apps.common import job_lock
from apps.notifications import scheduled_selectors as reads
from apps.notifications import scheduled_services as jobs
from apps.notifications.models import Notification
from apps.orders import recurring_reminders
from apps.orders.models import OrderItem
from apps.orders.tests.test_customer_orders import place
from apps.payments.tests.fakes import FakeGateway
from apps.shopping.tests.conftest import make_product, make_user
from apps.vendors.models import TaggedStore

pytestmark = pytest.mark.django_db
NOW = timezone.now()


def told(user, kind="order_status"):
    return list(Notification.objects.filter(user=user, type=kind).order_by("language__language_code", "id"))


def pickup_item(world, seller, shop, buyer=None, **dates):
    """A self pickup item waiting at the counter; `dates` set pickupReadyDate / pickupExpiryDate."""
    buyer = buyer or make_user("buyer@example.com")
    order, item = place(buyer, make_product(world, seller, shop), status="pickup_ready", is_self_pickup=1)
    OrderItem.objects.filter(pk=item.pk).update(**dates)
    item.refresh_from_db()
    return buyer, order, item


# ------------------------------------------------------------------------------------------------ pick-up alerts
def test_a_ready_item_tells_the_customer_once_in_both_languages(world, seller, shop):
    buyer, order, item = pickup_item(world, seller, shop, pickupReadyDate=NOW - timedelta(hours=1))
    assert jobs.pickup_ready(NOW) == {"told": 1, "turned off": 0}
    rows = told(buyer)
    assert [r.language.language_code for r in rows] == ["en", "es"] and {r.type_id for r in rows} == {order.pk}
    assert rows[0].title == "Order ready for pick up" and f"#{item.custom_order_item_id} is ready" in rows[0].data
    assert rows[1].title == "Pedido listo para recoger"
    assert jobs.pickup_ready(NOW) == {"told": 0, "turned off": 0} and len(told(buyer)) == 2  # a repeat adds nothing


def test_ready_alert_leaves_out_old_other_kinds_and_switched_off_users(world, seller, shop):
    old, *_ = pickup_item(world, seller, shop, pickupReadyDate=NOW - timedelta(days=3))
    buyer, *_ = pickup_item(world, seller, shop, buyer=make_user("quiet@example.com"), pickupReadyDate=NOW)
    UserSetting.objects.create(user=buyer, pickup_ready=False)
    order, item = place(make_user("deliver@example.com"), make_product(world, seller, shop), status="pickup_ready")
    OrderItem.objects.filter(pk=item.pk).update(pickupReadyDate=NOW)  # not a pickup order
    assert jobs.pickup_ready(NOW) == {"told": 0, "turned off": 1}
    assert not Notification.objects.exists() and old.pk


def test_a_ready_item_is_told_by_a_later_run_when_the_hourly_one_was_missed(world, seller, shop):
    buyer, *_ = pickup_item(world, seller, shop, pickupReadyDate=NOW - timedelta(hours=5))
    assert jobs.pickup_ready(NOW)["told"] == 1 and len(told(buyer)) == 2


def test_waiting_means_ready_for_a_day_not_ready_within_the_last_day(world, seller, shop):
    fresh, *_ = pickup_item(world, seller, shop, pickupReadyDate=NOW - timedelta(hours=2))
    stale, *_ = pickup_item(
        world, seller, shop, buyer=make_user("late@example.com"), pickupReadyDate=NOW - timedelta(days=2)
    )
    ancient, *_ = pickup_item(
        world, seller, shop, buyer=make_user("old@example.com"), pickupReadyDate=NOW - timedelta(days=90)
    )
    assert jobs.pickup_waiting(NOW) == {"told": 1, "turned off": 0}
    assert told(fresh) == [] and told(ancient) == [] and told(stale)[0].title == "Pick up pending"
    assert jobs.pickup_waiting(NOW)["told"] == 0


def test_expiry_warns_two_days_ahead_without_closing_the_item(world, seller, shop):
    soon, _, near = pickup_item(world, seller, shop, pickupExpiryDate=NOW + timedelta(hours=30))
    later, _, far = pickup_item(
        world, seller, shop, buyer=make_user("far@example.com"), pickupExpiryDate=NOW + timedelta(days=9)
    )
    assert jobs.pickup_expiry(NOW) == {"warned": 1, "closed as expired": 0}
    near.refresh_from_db(), far.refresh_from_db()
    assert near.status == "pickup_ready" and far.status == "pickup_ready"  # Laravel closed every one of these
    assert told(soon)[0].title == "Pick up expiring" and told(later) == []
    assert jobs.pickup_expiry(NOW)["warned"] == 0


def test_expiry_closes_an_item_whose_time_has_passed_and_says_so_once(world, seller, shop):
    buyer, order, item = pickup_item(world, seller, shop, pickupExpiryDate=NOW - timedelta(hours=3))
    assert jobs.pickup_expiry(NOW) == {"warned": 0, "closed as expired": 1}
    item.refresh_from_db()
    assert item.status == "expired"
    assert [r.title for r in told(buyer)] == ["Pick up has expired", "La recogida ha vencido"]
    assert jobs.pickup_expiry(NOW) == {"warned": 0, "closed as expired": 0} and len(told(buyer)) == 2


def test_a_customer_can_turn_expiry_alerts_off_but_the_item_still_closes(world, seller, shop):
    buyer, _, item = pickup_item(world, seller, shop, pickupExpiryDate=NOW - timedelta(minutes=5))
    UserSetting.objects.create(user=buyer, pickup_expiry=False)
    assert jobs.pickup_expiry(NOW)["closed as expired"] == 1
    item.refresh_from_db()
    assert item.status == "expired" and told(buyer) == []


# ------------------------------------------------------------------------------------------------ low stock
def test_a_vendor_is_told_once_a_week_when_stock_is_at_the_minimum(world, seller, shop):
    low = make_product(world, seller, shop, name="Lamp", quantity=5, total_quantity=3)
    make_product(world, seller, shop, name="Plenty", quantity=5, total_quantity=50)
    make_product(world, seller, shop, name="Gone", quantity=5, total_quantity=1, is_deleted=True)
    assert jobs.low_stock(NOW) == {"products at the minimum": 1, "vendors told": 1}
    rows = told(seller, "product_threshold")
    assert [r.language.language_code for r in rows] == ["en", "es"] and rows[0].type_id == low.pk
    assert rows[0].data == "Your product item (Lamp) has reached minimum threshold value."
    assert "Lamp (es)" in rows[1].data
    assert jobs.low_stock(NOW + timedelta(days=1))["vendors told"] == 0  # not every day, as Laravel did
    assert jobs.low_stock(NOW + timedelta(days=8))["vendors told"] == 1


def test_low_stock_of_a_product_whose_owner_is_gone_does_not_stop_the_job(world, seller, shop):
    orphan = make_product(world, seller, shop, quantity=5, total_quantity=1)
    type(orphan).objects.filter(pk=orphan.pk).update(created_by=99999)
    mine = make_product(world, seller, shop, name="Mine", quantity=5, total_quantity=1)
    assert jobs.low_stock(NOW)["vendors told"] == 1 and told(seller, "product_threshold")[0].type_id == mine.pk


# ------------------------------------------------------------------------------------------------ announcements
def announce(world, shop, vendor, language="en", title="Sale", **times):
    return Announcement.objects.create(
        vendor=vendor, store=shop, language=world[language], title=title if language == "en" else f"{title} ES",
        description="Everything is cheaper", announce_at=times.get("start", NOW - timedelta(days=1)),
        expire_at=times.get("end", NOW + timedelta(days=3)),
    )  # fmt: skip


def test_followers_are_told_once_about_a_running_announcement_in_each_language(world, seller, shop):
    follower, other = make_user("f@example.com"), make_user("o@example.com")
    TaggedStore.objects.create(user=follower, store=shop)
    start, end = NOW - timedelta(days=1), NOW + timedelta(days=3)
    en = announce(world, shop, seller, "en", start=start, end=end)
    announce(world, shop, seller, "es", start=start, end=end)
    assert jobs.announcements(NOW) == {"announcements running": 1, "notifications told": 1}
    rows = told(follower, "announcement")
    assert [(r.language.language_code, r.title) for r in rows] == [("en", "Sale"), ("es", "Sale ES")]
    assert {r.type_id for r in rows} == {en.pk} and told(other, "announcement") == []
    assert jobs.announcements(NOW)["notifications told"] == 0


def test_announcements_not_running_or_not_wanted_tell_nobody(world, seller, shop):
    muted, gone = make_user("m@example.com"), make_user("g@example.com")
    TaggedStore.objects.create(user=muted, store=shop)
    TaggedStore.objects.create(user=gone, store=shop, receive_notification=0)
    UserSetting.objects.create(user=muted, tagged_stores=False)
    announce(world, shop, seller, start=NOW + timedelta(days=2), end=NOW + timedelta(days=5))  # not started
    announce(world, shop, seller, title="Past", start=NOW - timedelta(days=9), end=NOW - timedelta(days=1))
    assert jobs.announcements(NOW)["notifications told"] == 0
    announce(world, shop, seller, title="Now")
    assert jobs.announcements(NOW) == {"announcements running": 1, "notifications told": 0}  # muted and unwanted


# ------------------------------------------------------------------------------------------------ clean-up
def note(user, days, **kw):
    when = NOW - timedelta(days=days)
    return Notification.objects.create(user=user, type="x", title="t", data="d", created_at=when, updated_at=when, **kw)


def test_notifications_are_deleted_after_the_users_own_period_or_seven_days(world):
    plain, keeper, weekly, odd = (make_user(f"{n}@example.com") for n in ("p", "k", "w", "o"))
    UserSetting.objects.create(user=keeper, delete_after="30 days")
    UserSetting.objects.create(user=weekly, delete_after="2 weeks")
    UserSetting.objects.create(user=odd, delete_after="whenever")
    rows = {
        "plain 9": note(plain, 9), "plain 3": note(plain, 3), "keeper 9": note(keeper, 9), "keeper 40": note(keeper, 40),
        "weekly 15": note(weekly, 15), "weekly 10": note(weekly, 10), "odd 9": note(odd, 9),
    }  # fmt: skip
    assert jobs.delete_older(NOW) == {"notifications deleted": 4}
    for row in rows.values():
        row.refresh_from_db()
    deleted = sorted(k for k, v in rows.items() if v.is_deleted)
    assert deleted == ["keeper 40", "odd 9", "plain 9", "weekly 15"]
    assert jobs.delete_older(NOW) == {"notifications deleted": 0}


def test_period_text_reads_days_weeks_months_years_and_falls_back():
    assert [reads.keep_days(t) for t in ("7 days", "1 day", "2 weeks", "1 month", "1 Year", "3 MONTHS")] == [
        7,
        1,
        14,
        30,
        365,
        90,
    ]
    assert [reads.keep_days(t) for t in (None, "", "soon", "-3 days", "99999 days")] == [7, 7, 7, 7, 7]


# ------------------------------------------------------------------------------------------------ the commands
def test_each_command_runs_and_reports(world, seller, shop):
    pickup_item(world, seller, shop, pickupReadyDate=NOW)
    for name in (
        "delete_older_notifications", "package_pickup_ready", "package_pickup_waiting", "package_pickup_expiry",
        "min_threshold_reached", "notify_announcements",
    ):  # fmt: skip
        out = StringIO()
        call_command(name, stdout=out)
        assert out.getvalue().startswith(f"{name}: ")
    assert Notification.objects.filter(title="Order ready for pick up").count() == 1


def test_a_job_that_is_already_running_is_skipped(monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def busy(name):
        yield False

    monkeypatch.setattr(job_lock, "job_lock", busy)
    lines, ran = [], []
    assert job_lock.run_job("x", lambda: ran.append(1) or 1, lines.append) is None
    assert ran == [] and "another run is still working" in lines[0]


def test_the_real_lock_is_taken_and_given_back():
    with job_lock.job_lock("same-name") as first:
        assert first is True
    with job_lock.job_lock("same-name") as again:  # released: the next run can start
        assert again is True


# ------------------------------------------------------------------------------------------------ recurring orders
@pytest.fixture
def gateway(settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.subscriptions = {}
    return FakeGateway()


def recurring_item(world, seller, shop, email="r@example.com", days=30, **fields):
    buyer = make_user(email, first_name="Rita")
    _, item = place(
        buyer,
        make_product(world, seller, shop, name="Coffee"),
        recurring={"recurrence_days": days, "recurrence_title": "Monthly"},
    )
    OrderItem.objects.filter(pk=item.pk).update(**fields)
    item.refresh_from_db()
    return buyer, item


def test_sync_takes_the_provider_date_and_closes_a_vanished_subscription(world, seller, shop, gateway):
    _, live = recurring_item(world, seller, shop, "a@example.com", stripe_subscription_id="sub_live")
    _, gone = recurring_item(world, seller, shop, "b@example.com", stripe_subscription_id="sub_gone")
    _, down = recurring_item(world, seller, shop, "c@example.com", stripe_subscription_id="boom")
    _, future = recurring_item(
        world, seller, shop, "d@example.com", stripe_subscription_id="sub_x", next_billing_date=NOW + timedelta(days=20)
    )
    FakeGateway.subscriptions = {
        "sub_live": {"status": "active", "next_billing_ts": int((NOW + timedelta(days=9)).timestamp())},
        "sub_gone": None,
    }
    assert recurring_reminders.sync_billing_dates(gateway, NOW) == {"synced": 1, "closed": 1, "provider unreachable": 1}
    for row in (live, gone, down, future):
        row.refresh_from_db()
    assert abs((live.next_billing_date - (NOW + timedelta(days=9))).total_seconds()) < 2
    assert gone.subscription_status == "cancelled" and gone.next_billing_date is None and gone.subscription_cancelled_at
    assert down.subscription_status == "active" and down.next_billing_date is None  # tried again tomorrow
    assert future.next_billing_date is not None  # a known future date never calls the provider


def test_a_cancelled_provider_status_closes_the_item(world, seller, shop, gateway):
    _, item = recurring_item(world, seller, shop, stripe_subscription_id="sub_dead")
    FakeGateway.subscriptions = {"sub_dead": {"status": "canceled", "next_billing_ts": None}}
    assert recurring_reminders.sync_billing_dates(gateway, NOW)["closed"] == 1
    item.refresh_from_db()
    assert item.subscription_status == "cancelled"


def test_a_reminder_goes_out_five_days_ahead_once_per_date(world, seller, shop):
    buyer, item = recurring_item(world, seller, shop, next_billing_date=NOW + timedelta(days=3))
    _, too_far = recurring_item(world, seller, shop, "far@example.com", next_billing_date=NOW + timedelta(days=12))
    _, daily = recurring_item(
        world, seller, shop, "daily@example.com", days=1, next_billing_date=NOW + timedelta(days=2)
    )
    assert recurring_reminders.send_reminders(NOW) == {"reminders sent": 1, "not needed": 1, "mail failed": 0}
    (sent,) = mail.outbox
    assert sent.to == ["r@example.com"] and sent.subject == "Your next recurring order"
    html = sent.alternatives[0][0]
    assert "Coffee" in html and "Monthly" in html and "Skip or Cancel" in html and "Hello Rita," in html
    item.refresh_from_db(), too_far.refresh_from_db()
    assert item.reminder_sent_for == (NOW + timedelta(days=3)).date() and too_far.reminder_sent_for is None
    assert recurring_reminders.send_reminders(NOW)["reminders sent"] == 0  # the same date is never told twice
    assert buyer.pk and daily.pk


def test_a_skipped_order_gets_a_new_reminder_for_its_new_date(world, seller, shop):
    _, item = recurring_item(world, seller, shop, next_billing_date=NOW + timedelta(days=3))
    recurring_reminders.send_reminders(NOW)
    OrderItem.objects.filter(pk=item.pk).update(next_billing_date=NOW + timedelta(days=33), reminder_sent_for=None)
    assert recurring_reminders.send_reminders(NOW + timedelta(days=30))["reminders sent"] == 1


def test_the_mail_is_in_the_customers_language(world, seller, shop):
    buyer, _ = recurring_item(world, seller, shop, next_billing_date=NOW + timedelta(days=2))
    UserSetting.objects.create(user=buyer, default_language=2)
    recurring_reminders.send_reminders(NOW)
    assert (
        mail.outbox[0].subject == "Tu próximo pedido recurrente" and "Coffee (es)" in mail.outbox[0].alternatives[0][0]
    )


def test_a_failed_mail_is_not_recorded_so_tomorrow_tries_again(world, seller, shop, monkeypatch):
    _, item = recurring_item(world, seller, shop, next_billing_date=NOW + timedelta(days=2))
    monkeypatch.setattr(
        "apps.orders.recurring_mail.mail.send", lambda **kw: (_ for _ in ()).throw(OSError("smtp down"))
    )
    assert recurring_reminders.send_reminders(NOW) == {"reminders sent": 0, "not needed": 0, "mail failed": 1}
    item.refresh_from_db()
    assert item.reminder_sent_for is None


def test_the_whole_run_and_its_command(world, seller, shop, gateway):
    recurring_item(world, seller, shop, stripe_subscription_id="sub_a")
    FakeGateway.subscriptions = {
        "sub_a": {"status": "active", "next_billing_ts": int((NOW + timedelta(days=2)).timestamp())}
    }
    out = StringIO()
    call_command("recurring_order_reminder", stdout=out)
    assert (
        out.getvalue().startswith("recurring_order_reminder: synced 1, closed 0")
        and "reminders sent 1" in out.getvalue()
    )


def test_without_a_payment_provider_the_run_still_sends_reminders(world, seller, shop, settings):
    settings.STRIPE_SECRET_KEY = ""
    settings.PAYMENT_GATEWAY = "apps.payments.payment_gateway.StripeGateway"
    recurring_item(world, seller, shop, next_billing_date=NOW + timedelta(days=2))
    result = recurring_reminders.run(NOW)
    assert result["reminders sent"] == 1 and "not set up" in str(result["provider unreachable"])


def test_user_model_import_is_used():
    assert User  # keeps the import list honest if the helpers above change
