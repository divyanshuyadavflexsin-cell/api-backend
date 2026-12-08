import json
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.authn.tokens import issue_token
from apps.configuration.models import GeneralSetting
from apps.locations.models import Country, Language
from apps.payments.tests.fakes import FakeGateway
from apps.subscriptions.models import Subscription

pytestmark = pytest.mark.django_db
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


@pytest.fixture(autouse=True)
def world(db, settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    for name in ("customers", "invoices", "owners", "defaults", "subscription_cards", "plan_subs", "schedules"):
        setattr(FakeGateway, name, {})
    FakeGateway.plans, FakeGateway.plan_calls, FakeGateway.cancelled, FakeGateway.plan_decline = [], [], [], None
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    now = timezone.now()
    GeneralSetting.objects.create(key_name="product_id", value="prod_members", created_at=now, updated_at=now)
    for nickname, cents, interval, count in [
        ("Basic", 3000, "month", 1),
        ("Pro", 6000, "month", 1),
        ("Lite", 2000, "month", 1),
        ("Yearly", 30000, "year", 1),
        ("Max", 9000, "month", 1),
    ]:
        FakeGateway().create_plan(
            product_id="prod_members", cents=cents, interval=interval, count=count, nickname=nickname
        )


def person(user_type, email, actions=ALL, country=1, **extra):
    permission = [
        {
            "name": "Subscriptions",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email,
        user_type=user_type,
        status=1,
        first_name="V",
        last_name="W",
        country_id=country,
        role=role.pk,
        **extra,
    )


def api(who, country=1):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID=str(country))
    return client


def plan_id(name):
    return next(p["id"] for p in FakeGateway.plans if p["nickname"] == name)


def card_for(vendor, card_id="pm_1"):
    FakeGateway.owners[card_id] = None  # a card nobody owns yet (just saved with Stripe)
    return card_id


def subscribe(who, name, card="pm_1"):
    return (
        api(who)
        .post("/api/v1/admin/subscription", {"plan_id": plan_id(name), "payment_method": card}, format="json")
        .json()
    )


def vendor(email="v@e.com", **extra):
    return person("vendor", email, **extra)


# ---------------------------------------------------------------- starting


def test_a_vendor_takes_a_plan_and_it_becomes_their_current_one():
    v = vendor()
    answer = subscribe(v, "Basic", card_for(v))
    assert answer["status"] and answer["message"] == "Subscription created successfully."
    row = Subscription.objects.get(user=v)
    assert (row.plan_nickname, int(row.plan_amount), row.status) == ("Basic", 30, "active")
    v.refresh_from_db()
    assert v.active_subscription_id == row.pk and v.stripe_customer_id
    current = api(v).get("/api/v1/admin/current-subscription").json()
    assert current["data"]["plan_nickname"] == "Basic" and current["pending_plan"] is None


def test_an_inactive_or_unknown_plan_cannot_be_taken():
    v = vendor()
    pm = card_for(v)
    admin = person("admin", "a@e.com")
    api(admin).post(
        "/api/v1/admin/update-plan", {"plan_id": plan_id("Pro"), "nickname": "Pro", "active": False}, format="json"
    )
    for bad in (plan_id("Pro"), "price_nope", "", "prod_members"):
        answer = api(v).post("/api/v1/admin/subscription", {"plan_id": bad, "payment_method": pm}, format="json").json()
        assert answer["status"] is False
    assert not Subscription.objects.exists()


def test_a_card_that_belongs_to_somebody_else_is_refused():
    v, w = vendor(), vendor("w@e.com")
    FakeGateway.customers = {"cus_other": [{"id": "pm_other", "last4": "1111"}]}
    w.stripe_customer_id = "cus_w"
    w.save()
    answer = subscribe(v, "Basic", "pm_other")
    assert answer["status"] is False and "does not belong" in answer["message"]
    assert not Subscription.objects.exists()


def test_a_declined_card_starts_nothing_and_says_why():
    v = vendor()
    FakeGateway.plan_decline = "Your card was declined."
    answer = subscribe(v, "Basic", card_for(v))
    assert answer == {"status": False, "message": "Your card was declined.", "code": 200}
    assert not Subscription.objects.exists()


def test_asking_twice_does_not_make_a_second_membership():
    v = vendor()
    pm = card_for(v)
    subscribe(v, "Basic", pm)
    assert subscribe(v, "Basic", pm)["message"] == "You are already on this plan."
    assert Subscription.objects.filter(user=v).count() == 1


# ---------------------------------------------------------------- changing


def started(v, name="Basic"):
    pm = card_for(v)
    subscribe(v, name, pm)
    return pm


def test_an_upgrade_starts_now_credits_the_unused_days_and_charges_the_rest():
    v = vendor()
    pm = started(v)
    row = Subscription.objects.get(user=v)
    now = timezone.now()
    Subscription.objects.filter(pk=row.pk).update(
        plan_period_start=now - timedelta(days=10), plan_period_end=now + timedelta(days=20)
    )
    preview = api(v).get(f"/api/v1/admin/subscription-preview?plan_id={plan_id('Pro')}").json()["data"]
    # 30 dollars for 30 days, 10 used: 20 days left = 20 dollars back, so 60 - 20 = 40 to pay now
    assert preview["action"] == "upgrade" and preview["credit"] == 2000 and preview["due_now"] == 4000
    assert (preview["days_left"], preview["days_total"]) == (20, 30)
    assert subscribe(v, "Pro", pm)["message"] == "Subscription updated successfully."
    row.refresh_from_db()
    assert (row.plan_nickname, int(row.plan_amount), row.pending_plan_id) == ("Pro", 60, None)
    assert ("switch", row.stripe_subscription_id, plan_id("Pro")) in FakeGateway.plan_calls


def test_a_downgrade_waits_for_the_end_of_the_paid_period():
    v = vendor()
    pm = started(v, "Pro")
    answer = subscribe(v, "Lite", pm)
    assert "downgrade scheduled" in answer["message"]
    row = Subscription.objects.get(user=v)
    assert (row.plan_nickname, int(row.plan_amount)) == ("Pro", 60)  # still the plan that was paid for
    assert row.pending_plan_id == plan_id("Lite") and row.stripe_schedule_id
    assert not [c for c in FakeGateway.plan_calls if c[0] == "switch"]
    current = api(v).get("/api/v1/admin/current-subscription").json()
    assert current["pending_plan"]["plan_nickname"] == "Lite"
    upcoming = api(v).get("/api/v1/admin/upcoming-plan").json()["data"]
    assert upcoming["current_plan"]["plan_nickname"] == "Pro" and upcoming["upcoming_plan"]["plan_nickname"] == "Lite"
    preview = api(v).get(f"/api/v1/admin/subscription-preview?plan_id={plan_id('Lite')}").json()["data"]
    assert preview["action"] == "downgrade" and preview["due_now"] == 0 and preview["starts_at"]


def test_when_the_paid_period_ends_the_planned_plan_takes_over():
    v = vendor()
    pm = started(v, "Pro")
    subscribe(v, "Lite", pm)
    row = Subscription.objects.get(user=v)
    # the provider renews on its own with the new plan once the period is over
    found = FakeGateway.plan_subs[row.stripe_subscription_id]
    found.update(plan=FakeGateway().read_plan(plan_id("Lite")), schedule=None)
    Subscription.objects.filter(pk=row.pk).update(plan_period_end=timezone.now() - timedelta(minutes=1))
    current = api(v).get("/api/v1/admin/current-subscription").json()
    assert current["data"]["plan_nickname"] == "Lite" and current["pending_plan"] is None
    assert api(v).get("/api/v1/admin/upcoming-plan").json()["data"] is None


def test_a_planned_downgrade_can_be_taken_back_and_an_upgrade_clears_it():
    v = vendor()
    pm = started(v, "Pro")
    subscribe(v, "Lite", pm)
    assert api(v).post("/api/v1/admin/cancel-planned-plan-change").json()["status"]
    row = Subscription.objects.get(user=v)
    assert row.pending_plan_id is None and not row.stripe_schedule_id
    assert api(v).post("/api/v1/admin/cancel-planned-plan-change").json()["status"] is False  # nothing is planned
    subscribe(v, "Lite", pm)
    assert subscribe(v, "Pro", pm)["message"] == "The planned plan change was cancelled."  # back to the plan they have
    subscribe(v, "Lite", pm)
    assert subscribe(v, "Max", pm)["message"] == "Subscription updated successfully."  # a dearer plan wins at once
    row.refresh_from_db()
    assert row.pending_plan_id is None and row.plan_nickname == "Max"


def test_plans_are_compared_by_what_they_cost_per_month_not_by_the_number_on_them():
    v = vendor()
    pm = started(v, "Basic")  # 30 a month
    FakeGateway().create_plan(product_id="prod_members", cents=40000, interval="year", count=1, nickname="Big year")
    FakeGateway().create_plan(product_id="prod_members", cents=7000, interval="week", count=1, nickname="Weekly")
    # 400 a year is ~33 a month: dearer than 30 -> an upgrade, even though 400 > 30 would also say so
    assert subscribe(v, "Big year", pm)["message"] == "Subscription updated successfully."
    # 70 a week is ~303 a month: an upgrade although 70 < 400
    assert subscribe(v, "Weekly", pm)["message"] == "Subscription updated successfully."
    # and 20 a month is cheaper than anything above: a planned downgrade
    assert "downgrade scheduled" in subscribe(v, "Lite", pm)["message"]


def test_a_declined_upgrade_leaves_the_plan_as_it_was():
    v = vendor()
    pm = started(v)
    FakeGateway.plan_decline = "Your card was declined."
    assert subscribe(v, "Pro", pm)["status"] is False
    assert Subscription.objects.get(user=v).plan_nickname == "Basic"


# ---------------------------------------------------------------- cancelling


def test_a_vendor_cancels_their_own_membership():
    v = vendor()
    started(v)
    row = Subscription.objects.get(user=v)
    answer = (
        api(v)
        .post("/api/v1/admin/cancel-subscription", {"subscription_id": row.stripe_subscription_id}, format="json")
        .json()
    )
    assert answer["message"] == "Subscription cancelled successfully."
    row.refresh_from_db()
    v.refresh_from_db()
    assert row.status == "cancelled" and v.active_subscription_id is None and v.subscription_status is False
    assert FakeGateway.cancelled == [row.stripe_subscription_id]
    assert api(v).get("/api/v1/admin/current-subscription").json()["data"] is None


def test_nobody_cancels_or_changes_another_vendors_membership():
    v, w = vendor(), vendor("w@e.com")
    started(v)
    mine = Subscription.objects.get(user=v)
    for who in (w, person("staff", "s@e.com"), person("sub_admin", "sa@e.com"), person("admin", "a@e.com")):
        body = {"subscription_id": mine.stripe_subscription_id}
        assert api(who).post("/api/v1/admin/cancel-subscription", body, format="json").json()["status"] is False
        body = {"subscription_id": mine.stripe_subscription_id, "plan_id": plan_id("Pro")}
        assert api(who).post("/api/v1/admin/update-subscription", body, format="json").json()["status"] is False
    assert FakeGateway.cancelled == []
    mine.refresh_from_db()
    assert mine.status == "active" and mine.plan_nickname == "Basic"


@pytest.mark.parametrize("bad", ["", None, "sub_other", "../x", 5])
def test_a_wrong_subscription_id_cancels_nothing(bad):
    v = vendor()
    started(v)
    answer = api(v).post("/api/v1/admin/cancel-subscription", {"subscription_id": bad}, format="json").json()
    assert answer["status"] is False and FakeGateway.cancelled == []


# ---------------------------------------------------------------- who sees and who may act


def team():
    v = vendor()
    staff = person("staff", "s@e.com")
    StaffMember.objects.create(
        user=staff, language_id=1, first_name="S", last_name="T", created_by=str(v.pk), is_deleted=False
    )
    return v, staff


def test_staff_see_their_vendors_membership_but_cannot_change_it():
    v, staff = team()
    pm = started(v)
    assert api(staff).get("/api/v1/admin/current-subscription").json()["data"]["plan_nickname"] == "Basic"
    assert api(staff).get("/api/v1/admin/subscription-list").json()["records"][0]["plan_nickname"] == "Basic"
    assert subscribe(staff, "Pro", pm)["status"] is False
    mine = Subscription.objects.get(user=v)
    body = {"subscription_id": mine.stripe_subscription_id}
    assert api(staff).post("/api/v1/admin/cancel-subscription", body, format="json").json()["status"] is False
    assert mine.plan_nickname == "Basic" and not FakeGateway.cancelled


def test_a_vendor_sees_only_their_own_subscriptions_and_an_admin_sees_the_countrys_vendors():
    v, w = vendor(), vendor("w@e.com")
    panama = vendor("p@e.com", country=2)
    for who in (v, w, panama):
        started(who) if who is v else subscribe(who, "Basic", card_for(who, f"pm_{who.pk}"))
    assert len(api(v).get("/api/v1/admin/subscription-list").json()["records"]) == 1
    admin = person("admin", "a@e.com")
    seen = api(admin).get("/api/v1/admin/subscription-list").json()
    assert {r["vendor_email"] for r in seen["records"]} == {"v@e.com", "w@e.com"}  # India only
    assert seen["active_subscription"] is None
    assert (
        api(person("admin", "a2@e.com"), country=2)
        .get("/api/v1/admin/subscription-list")
        .json()["records"][0]["vendor_email"]
        == "p@e.com"
    )


def test_the_list_filters_sorts_and_pages():
    v = vendor()
    pm = started(v)
    now = timezone.now()
    for n in range(4):
        Subscription.objects.create(
            user=v, stripe_subscription_id=f"sub_old{n}", stripe_customer_id="c", stripe_plan_id="p", plan_nickname=f"Old {n}",
            plan_amount=10, plan_amount_currency="usd", plan_interval="month", plan_interval_count=1, payer_email="v@e.com",
            plan_period_start=now, plan_period_end=now, status="cancelled", created_at=now, updated_at=now,
        )  # fmt: skip
    body = api(v).get("/api/v1/admin/subscription-list?per_page=2&page=2").json()
    assert body["paginate"][0] == {"total_records": 5, "current_page_records": 2}
    assert len(api(v).get("/api/v1/admin/subscription-list?keyword=old 3").json()["records"]) == 1
    assert len(api(v).get("/api/v1/admin/subscription-list?alphabetic_search=B").json()["records"]) == 1
    assert (
        api(v).get("/api/v1/admin/subscription-list?orderby=stripe_customer_id;drop").json()["status"]
    )  # not an order key
    assert api(v).get("/api/v1/admin/subscription-list").json()["active_subscription"]["plan_nickname"] == "Basic"
    assert pm


@pytest.mark.parametrize("kind", ["admin", "sub_admin"])
def test_admins_have_no_membership_to_change(kind):
    who = person(kind, "x@e.com")
    pm = card_for(who)
    assert subscribe(who, "Basic", pm)["status"] is False
    assert not Subscription.objects.exists()
    assert api(who).get("/api/v1/admin/current-subscription").json()["data"] is None
    assert api(who).get(f"/api/v1/admin/subscription-preview?plan_id={plan_id('Basic')}").json()["status"] is False


@pytest.mark.parametrize(
    "url,method,needs",
    [
        ("admin/subscription", "post", "ADD"),
        ("admin/update-subscription", "post", "EDIT"),
        ("admin/cancel-subscription", "post", "DELETE"),
        ("admin/cancel-planned-plan-change", "post", "EDIT"),
        ("admin/subscription-list", "get", "VIEW"),
        ("admin/current-subscription", "get", "VIEW"),
        ("admin/upcoming-plan", "get", "VIEW"),
        ("admin/subscription-preview", "get", "VIEW"),
    ],
)
def test_every_call_needs_its_permission_and_a_customer_or_stranger_gets_nowhere(url, method, needs):
    others = [a for a in ALL if a != needs]
    short = vendor("short@e.com", actions=others)
    assert getattr(api(short), method)("/api/v1/" + url).status_code == 403
    customer = User.objects.create(email="c@e.com", user_type="user", status=1, country_id=1)
    assert getattr(api(customer), method)("/api/v1/" + url).status_code == 403
    assert getattr(APIClient(), method)("/api/v1/" + url).status_code == 401
    assert not Subscription.objects.exists() and FakeGateway.plan_calls == []


def test_only_the_card_of_the_signed_in_vendor_pays():
    v, w = vendor(), vendor("w@e.com")
    started(v)
    FakeGateway.customers = {"cus_w": [{"id": "pm_w", "last4": "9999"}]}
    w.stripe_customer_id = "cus_w"
    w.save()
    answer = subscribe(v, "Pro", "pm_w")  # v tries to pay with w's card
    assert answer["status"] is False
    assert Subscription.objects.get(user=v).plan_nickname == "Basic"


def _stripe_subscription(price="price_old", schedule=None):
    from types import SimpleNamespace as N

    p = N(
        id=price,
        nickname="Basic",
        unit_amount=3000,
        currency="usd",
        active=True,
        recurring=N(interval="month", interval_count=1),
    )
    return N(
        id="sub_1", status="active", customer="cus_1", schedule=schedule, default_payment_method="pm_1",
        items=N(data=[N(id="si_1", price=p, current_period_start=100, current_period_end=200)]),
    )  # fmt: skip


def test_the_stripe_gateway_asks_stripe_for_exactly_what_the_rules_say(settings):
    from types import SimpleNamespace as N

    import stripe

    from apps.payments.payment_gateway import GatewayError, StripeGateway

    sent = {}

    def record(name, result):
        def call(*args, **kwargs):
            sent[name] = (args, kwargs.get("params"))
            return result

        return call

    settings.STRIPE_SECRET_KEY = "sk_test_not_real"
    gateway = StripeGateway()
    found = _stripe_subscription()
    gateway.client = N(
        v1=N(
            subscriptions=N(
                create=record("create", found), update=record("update", found), retrieve=lambda *a, **k: found
            ),
            prices=N(retrieve=lambda *a, **k: N(recurring=N(interval="month", interval_count=1))),
            subscription_schedules=N(
                create=record("schedule", N(id="sub_sched_1")),
                update=record("phases", None),
                release=record("release", None),
            ),
        )
    )
    gateway.start_plan_subscription(customer_id="cus_1", plan_id="price_new", payment_method_id="pm_1")
    assert sent["create"][1] == {
        "customer": "cus_1",
        "items": [{"price": "price_new"}],
        "default_payment_method": "pm_1",
        "payment_behavior": "error_if_incomplete",  # a declined card creates nothing
    }
    gateway.switch_plan_now("sub_1", plan_id="price_new", payment_method_id="pm_2")
    assert sent["update"][1] == {
        "items": [{"id": "si_1", "price": "price_new"}],
        "billing_cycle_anchor": {"type": "now"},  # the new plan starts today ...
        "proration_behavior": "create_prorations",  # ... and the unused days of the old one are credited
        "payment_behavior": "error_if_incomplete",
        "default_payment_method": "pm_2",
    }
    assert gateway.schedule_plan_change("sub_1", "price_new") == "sub_sched_1"
    assert sent["schedule"][1] == {"from_subscription": "sub_1"}
    assert sent["phases"][1]["phases"] == [
        {"items": [{"price": "price_old"}], "start_date": 100, "end_date": 200},  # the paid period stays as it is
        {  # then one period of the new plan
            "items": [{"price": "price_new"}],
            "duration": {"interval": "month", "interval_count": 1},
        },
    ]
    assert sent["phases"][1]["end_behavior"] == "release"

    def declined(*a, **k):
        raise stripe.CardError("declined", "card_declined", "card_declined")

    gateway.client.v1.subscriptions.create = declined
    with pytest.raises(GatewayError) as error:
        gateway.start_plan_subscription(customer_id="cus_1", plan_id="price_new", payment_method_id="pm_1")
    assert "declined" in str(error.value).lower()
