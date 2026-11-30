import json
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.orders.models import OrderItem
from apps.orders.tests.test_orders import api, order
from apps.orders.tests.test_orders import product as make_product
from apps.payments.models import Payment
from apps.subscriptions.models import Subscription
from apps.vendors.models import Store

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


def person(user_type, email, actions=("VIEW",), country=1):
    permission = [
        {
            "name": "Dashboard",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name="P", last_name="Q", country_id=country, role=role.pk
    )


def product(world, name, owner, country="india"):
    """A product whose store is in the same country (the orders helper leaves the store's country empty)."""
    made = make_product(world, name, owner, country)
    Store.objects.filter(pk=made.store_id).update(country_id=made.country_id)
    return made


def test_an_admin_sees_the_totals_of_the_country_and_a_vendor_only_their_own(world):
    admin, buyer, other = person("admin", "a@e.com"), person("user", "b@e.com"), person("user", "o@e.com")
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    pana = product(world, "Pana", wes, country="panama")
    order(world, buyer, [(mine, 2, "10"), (theirs, 1, "5")], code="A1")
    order(world, other, [(theirs, 1, "7")], code="A2")
    order(world, buyer, [(pana, 1, "9")], code="P1", country="panama")
    person("staff", "s@e.com")
    person("user", "pana@e.com", country=2)

    everything = api(admin).get(URL + "dashboard").json()["records"]
    assert everything["total_orders"] == 2 and everything["total_sales"] == "22.00"
    assert everything["total_users"] == 2  # the Panama customer is not counted
    assert everything["total_products"] == 2 and everything["total_stores"] == 2
    assert everything["total_staff"] == 1 and everything["total_sub_admin"] == 0

    mine_only = api(vera).get(URL + "dashboard").json()["records"]
    assert (mine_only["total_orders"], mine_only["total_sales"], mine_only["total_users"]) == (1, "10.00", 1)
    assert mine_only["total_products"] == 1 and mine_only["total_stores"] == 1 and mine_only["total_sub_admin"] == 0
    assert api(wes).get(URL + "dashboard").json()["records"]["total_sales"] == "12.00"


def test_payments_are_added_up_per_month_and_a_cancelled_item_is_not_a_sale(world):
    admin, buyer, vera = person("admin", "a@e.com"), person("user", "b@e.com"), person("supplier", "v@e.com")
    mine = product(world, "Mine", vera)
    _, (a, b) = order(world, buyer, [(mine, 1, "10"), (mine, 1, "30")], code="C1")
    OrderItem.objects.filter(pk=b.pk).update(status="cancelled")
    now = timezone.now()
    last_month = (now.replace(day=1) - timezone.timedelta(days=3)).replace(hour=12)
    for when, amount, country in ((now, "40", 1), (last_month, "15", 1), (now, "99", 2)):
        Payment.objects.create(
            user=buyer, amount=Decimal(amount), created_at=when, status="succeeded", country_id=country
        )
    Subscription.objects.create(
        user=vera,
        status="active",
        plan_amount=1,
        plan_interval_count=1,
        plan_period_start=now,
        plan_period_end=now,
        created_at=now,
        updated_at=now,
    )
    body = api(admin).get(URL + "dashboard").json()["records"]
    assert body["total_sales"] == "10.00"
    assert body["current_month_payment"] == "40.00" and body["last_month_payment"] == "15.00"
    assert body["total_payments"] == "55.00"  # Panama's 99 is not India's
    assert (body["active_subscriptions"], body["total_subscriptions"]) == (1, 1)
    assert api(vera).get(URL + "dashboard").json()["records"]["total_subscriptions"] == 1


def test_the_sales_report_groups_by_year_month_and_week_and_keeps_cancellations_apart(world):
    admin, buyer, vera = person("admin", "a@e.com"), person("user", "b@e.com"), person("supplier", "v@e.com")
    wes = person("supplier", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    _, (a, b, c) = order(world, buyer, [(mine, 1, "10"), (mine, 1, "30"), (theirs, 1, "5")], code="T1")
    OrderItem.objects.filter(pk=a.pk).update(created_at=timezone.make_aware(timezone.datetime(2025, 3, 5, 10)))
    OrderItem.objects.filter(pk=b.pk).update(
        created_at=timezone.make_aware(timezone.datetime(2025, 3, 20, 10)), status="cancelled"
    )
    OrderItem.objects.filter(pk=c.pk).update(created_at=timezone.make_aware(timezone.datetime(2026, 1, 2, 10)))

    body = api(admin).get(URL + "sales-cancellation-report").json()["records"]
    assert body["summary"] == {
        "total_sales_amount": 15.0,
        "total_cancelled_amount": 30.0,
        "net_sales_amount": -15.0,
        "cancellation_rate": 200.0,
    }
    assert [(r["year"], r["sales_amount"]) for r in body["by_year"]["sales"]] == [("2025", 10.0), ("2026", 5.0)]
    assert [(r["year"], r["cancelled_amount"]) for r in body["by_year"]["cancelled"]] == [("2025", 30.0)]
    assert body["by_month"]["sales"][0]["month"] == "2025-03"
    assert body["by_month"]["sales"][0]["month_name"] == "March 2025"
    week = body["by_week"]["sales"][0]
    assert week["week"] == "2025-W10" and week["week_start"] == "2025-03-03" and week["week_end"] == "2025-03-09"

    ranged = api(admin).get(URL + "sales-cancellation-report?start_date=2026-01-01&end_date=2026-12-31").json()
    assert ranged["records"]["summary"]["total_sales_amount"] == 5.0
    by_vendor = api(admin).get(URL + f"sales-cancellation-report?vendor_id={vera.pk}").json()["records"]
    assert by_vendor["summary"]["total_sales_amount"] == 10.0
    assert api(wes).get(URL + "sales-cancellation-report").json()["records"]["summary"]["total_sales_amount"] == 5.0
    # a vendor cannot look at another vendor's sales by asking for their id
    own = api(wes).get(URL + f"sales-cancellation-report?vendor_id={vera.pk}").json()["records"]
    assert own["summary"]["total_sales_amount"] == 0


def test_bad_dates_are_refused_and_the_dashboard_needs_its_permission(world):
    admin, nobody = person("admin", "a@e.com"), person("supplier", "n@e.com", actions=())
    client = api(admin)
    assert client.get(URL + "sales-cancellation-report?start_date=nope").json()["status"] is False
    assert (
        client.get(URL + "sales-cancellation-report?start_date=2026-02-01&end_date=2026-01-01").json()["status"]
        is False
    )
    assert api(nobody).get(URL + "dashboard").json()["status"] is False
    assert api(nobody).get(URL + "sales-cancellation-report").json()["status"] is False


def test_only_an_admin_gets_the_vendor_filter_list(world):
    admin, vera = person("admin", "a@e.com"), person("supplier", "v@e.com")
    product(world, "Mine", vera)
    assert [v["id"] for v in api(admin).get(URL + "vendor/list-by-country").json()["records"]] == [vera.pk]
    assert api(vera).get(URL + "vendor/list-by-country").json()["records"] == []


def test_the_vendor_filter_lists_every_vendor_of_the_country_even_one_without_a_store_yet(world):
    admin, with_store = person("admin", "a@e.com"), person("supplier", "v@e.com")
    no_store, abroad = person("supplier", "n@e.com"), person("supplier", "p@e.com", country=2)
    product(world, "Mine", with_store)
    ids = [v["id"] for v in api(admin).get(URL + "vendor/list-by-country").json()["records"]]
    assert set(ids) == {with_store.pk, no_store.pk} and abroad.pk not in ids
