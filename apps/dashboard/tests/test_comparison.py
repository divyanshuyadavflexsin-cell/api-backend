from datetime import date, datetime

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Category, ProductCategoryMapping
from apps.dashboard.comparison import AGE_GROUPS, years_ago
from apps.dashboard.tests.test_dashboard import person, product
from apps.locations.models import Address, District, State, Township
from apps.orders.models import Order, OrderItem
from apps.orders.tests.test_orders import api, order

pytestmark = pytest.mark.django_db
URL = "/api/v1/"


def when(year, month, day, hour=12):
    return timezone.make_aware(datetime(year, month, day, hour))


def place(world, buyer, items, day, code, **fields):
    """An order made on a given day (the helper makes it now)."""
    made, rows = order(world, buyer, items, code=code)
    Order.objects.filter(pk=made.pk).update(created_at=day, **fields)
    return made, rows


def compare(client, *periods, granularity="day"):
    body = {"granularity": granularity, "periods": [{"from": a, "to": b, "filters": f} for a, b, f in periods]}
    return client.post(URL + "vendor/sales-comparison", body, format="json").json()


def totals(body, index=0):
    return body["records"]["periods"][index]["totals"]


def test_two_periods_line_up_day_by_day_and_every_metric_adds_up(world):
    admin, a, b = person("admin", "a@e.com"), person("user", "a1@e.com"), person("user", "b1@e.com")
    vera = person("supplier", "v@e.com")
    mine = product(world, "Mine", vera)
    _, (i1, i2) = place(world, a, [(mine, 2, "10"), (mine, 1, "30")], when(2026, 3, 2), "C1")
    OrderItem.objects.filter(pk=i2.pk).update(status="cancelled")
    place(world, b, [(mine, 3, "45")], when(2026, 3, 2), "C2")
    place(world, a, [(mine, 1, "5")], when(2026, 4, 1), "C3")

    body = compare(api(admin), ("2026-03-01", "2026-03-03", {}), ("2026-04-01", "2026-04-03", {}))
    assert body["status"] is True
    first, second = body["records"]["periods"]
    assert [p["date"] for p in first["points"]] == ["2026-03-01", "2026-03-02", "2026-03-03"]
    assert len(second["points"]) == 3  # the same length, so the charts line up
    day = first["points"][1]
    assert day == {
        "date": "2026-03-02",
        "total_sales": 55.0,  # the 30 of the cancelled item is not a sale
        "total_orders": 2,
        "total_customers": 2,
        "total_units_sold": 5,
        "average_order_value": 27.5,
        "cancelled_orders": 1,
        "cancelled_amount": 30.0,
        "cancelled_units": 1,
    }
    assert first["points"][0]["total_sales"] == 0 and first["points"][2]["total_orders"] == 0
    assert totals(body)["total_sales"] == 55.0 and totals(body, 1)["total_sales"] == 5.0
    assert [m["value"] for m in body["records"]["metrics"]][0] == "total_sales"


def test_a_month_by_day_and_a_year_by_month_use_real_month_ends(world):
    admin, a = person("admin", "a@e.com"), person("user", "a1@e.com")
    mine = product(world, "Mine", person("supplier", "v@e.com"))
    place(world, a, [(mine, 1, "10")], when(2026, 2, 28), "F1")
    place(world, a, [(mine, 1, "20")], when(2026, 12, 31, 23), "F2")
    client = api(admin)

    february = compare(client, ("2026-02-01", "2026-02-28", {}))["records"]["periods"][0]
    assert len(february["points"]) == 28 and february["points"][-1]["total_sales"] == 10.0

    year = compare(client, ("2026-01-01", "2026-12-31", {}), granularity="month")["records"]["periods"][0]
    assert [p["date"] for p in year["points"]][:2] == ["2026-01", "2026-02"] and len(year["points"]) == 12
    assert year["points"][1]["total_sales"] == 10.0 and year["points"][11]["total_sales"] == 20.0


def test_each_filter_narrows_the_sales(world):
    admin = person("admin", "a@e.com")
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    young = User.objects.create(
        email="y@e.com", user_type="user", status=1, country_id=1, gender="Female", dob=years_ago(date.today(), 30)
    )
    old = User.objects.create(
        email="o@e.com", user_type="user", status=1, country_id=1, gender="male", dob=years_ago(date.today(), 70)
    )
    shirt, shoe = product(world, "Shirt", vera), product(world, "Shoe", wes)
    top = Category.objects.create(country=world["india"])
    sub = Category.objects.create(country=world["india"], parent=top)
    ProductCategoryMapping.objects.create(product=shirt, category=sub)
    state = State.objects.create(name="S", country=world["india"])
    district = District.objects.create(name="D1", country=world["india"], state=state)
    other = District.objects.create(name="D2", country=world["india"], state=state)
    town = Township.objects.create(name="Alpha", country=world["india"], district=district, updated_at=timezone.now())
    Township.objects.create(name="Beta", country=world["india"], district=other, updated_at=timezone.now())
    home = Address.objects.create(user=young, language=world["en"], township="alpha", state=state)
    away = Address.objects.create(user=old, language=world["en"], township="Beta", state=state)
    day = when(2026, 5, 10)
    place(world, young, [(shirt, 1, "100")], day, "G1", address=home)
    place(world, old, [(shoe, 1, "40")], day, "G2", address=away)
    client = api(admin)

    def sales(filters):
        return totals(compare(client, ("2026-05-01", "2026-05-31", filters)))["total_sales"]

    assert sales({}) == 140.0
    assert sales({"vendor_ids": [vera.pk]}) == 100.0 and sales({"vendor_ids": f"{wes.pk}"}) == 40.0
    assert sales({"customer_ids": [old.pk]}) == 40.0
    assert sales({"product_ids": [shoe.pk]}) == 40.0
    assert sales({"category_id": top.pk}) == 100.0  # a category reaches the products of its subcategories
    assert sales({"subcategory_id": sub.pk}) == 100.0 and sales({"category_id": sub.pk + 99}) == 0
    assert sales({"age_group": "26-35"}) == 100.0 and sales({"age_group": "66+"}) == 40.0
    assert sales({"age_group": "46-55"}) == 0
    assert sales({"gender": "FEMALE"}) == 100.0 and sales({"gender": "all"}) == 140.0
    assert sales({"state_id": state.pk}) == 140.0 and sales({"state_id": state.pk + 99}) == 0
    assert sales({"district_id": district.pk}) == 100.0 and sales({"district_id": other.pk}) == 40.0
    assert sales({"township_id": town.pk}) == 100.0
    assert sales({"vendor_ids": [vera.pk], "gender": "male"}) == 0  # filters add up


def test_a_vendor_compares_only_their_own_sales_whatever_they_ask_for(world):
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    buyer = person("user", "b@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    place(world, buyer, [(mine, 1, "10"), (theirs, 1, "25")], when(2026, 6, 5), "H1")
    client = api(vera)
    assert totals(compare(client, ("2026-06-01", "2026-06-30", {})))["total_sales"] == 10.0
    asked = compare(client, ("2026-06-01", "2026-06-30", {"vendor_ids": [wes.pk]}))
    assert totals(asked)["total_sales"] == 0


def test_bad_requests_are_refused_with_a_message(world):
    admin = person("admin", "a@e.com")
    client = api(admin)
    ok_period = ("2026-01-01", "2026-01-31", {})
    assert compare(client, ("nope", "2026-01-31", {}))["status"] is False
    assert "after or equal" in compare(client, ("2026-02-01", "2026-01-01", {}))["message"]
    assert "at most" in compare(client, ok_period, ok_period, ok_period)["message"]
    assert "at most" in compare(client, ("2020-01-01", "2026-01-01", {}))["message"]
    assert "age group" in compare(client, ("2026-01-01", "2026-01-31", {"age_group": "1-2"}))["message"]
    assert "day or by month" in compare(client, ok_period, granularity="week")["message"]
    assert client.post(URL + "vendor/sales-comparison", {"granularity": "day"}, format="json").json()["status"] is False
    assert compare(api(person("supplier", "n@e.com", actions=())), ok_period)["status"] is False


def test_the_age_groups_cover_every_adult_without_gaps():
    assert [(lo, hi) for _n, lo, hi in AGE_GROUPS][:2] == [(18, 25), (26, 35)]
    assert AGE_GROUPS[-1][2] is None
    assert years_ago(date(2024, 2, 29), 1) == date(2023, 2, 28) and years_ago(date(2026, 3, 1), 30) == date(1996, 3, 1)


def test_every_period_says_where_its_sales_came_from_and_the_parts_add_up_to_the_total(world):
    admin, a, b = person("admin", "a@e.com"), person("user", "a1@e.com"), person("user", "b1@e.com")
    User.objects.filter(pk=a.pk).update(gender="male", dob=date(1990, 1, 1))
    User.objects.filter(pk=b.pk).update(gender="female")
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    place(world, a, [(mine, 2, "10"), (theirs, 1, "30")], when(2026, 3, 2), "C1")
    place(world, b, [(mine, 1, "5")], when(2026, 3, 3), "C2")

    body = compare(api(admin), ("2026-03-01", "2026-03-31", {}))
    period = body["records"]["periods"][0]
    assert body["records"]["scope"] == "All vendors"
    parts = period["breakdowns"]
    assert {"category", "vendor", "gender", "age_group", "state", "product"} <= parts.keys()
    for name, rows in parts.items():
        assert round(sum(r["sales"] for r in rows), 2) == period["totals"]["total_sales"] == 45.0, name
    assert {r["label"]: r["sales"] for r in parts["gender"]} == {"Male": 40.0, "Female": 5.0}
    assert {r["label"] for r in parts["age_group"]} == {"36-45", "Not specified"}


def test_a_vendor_gets_no_vendor_breakdown_and_only_their_own_figures(world):
    a = person("user", "a1@e.com")
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    place(world, a, [(mine, 1, "10"), (theirs, 1, "30")], when(2026, 3, 2), "C1")

    body = compare(api(vera), ("2026-03-01", "2026-03-31", {}))
    period = body["records"]["periods"][0]
    assert body["records"]["scope"] == "Your store only"
    assert "vendor" not in period["breakdowns"]
    assert sum(r["sales"] for r in period["breakdowns"]["product"]) == 10.0


def test_an_admin_can_ask_for_a_line_for_each_vendor_and_the_lines_add_up_to_the_combined_one(world):
    admin, a = person("admin", "a@e.com"), person("user", "a1@e.com")
    vera, wes = person("supplier", "v@e.com"), person("supplier", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    place(world, a, [(mine, 2, "10"), (theirs, 1, "30")], when(2026, 3, 2), "C1")
    place(world, a, [(mine, 1, "5")], when(2026, 3, 3), "C2")

    body = {"granularity": "day", "split_by_vendor": True, "periods": [{"from": "2026-03-01", "to": "2026-03-03"}]}
    period = api(admin).post(URL + "vendor/sales-comparison", body, format="json").json()["records"]["periods"][0]
    lines = period["vendor_series"]
    assert [line["vendor_id"] for line in lines] == [wes.pk, vera.pk]  # the one with the most sales first
    assert all(len(line["points"]) == 3 for line in lines)
    for i, combined in enumerate(period["points"]):
        assert round(sum(line["points"][i]["total_sales"] for line in lines), 2) == combined["total_sales"]

    plain = {"granularity": "day", "periods": [{"from": "2026-03-01", "to": "2026-03-03"}]}
    assert (
        "vendor_series"
        not in api(admin).post(URL + "vendor/sales-comparison", plain, format="json").json()["records"]["periods"][0]
    )
    # a vendor cannot ask for it: they only ever see themselves
    mine_only = api(vera).post(URL + "vendor/sales-comparison", body, format="json").json()["records"]["periods"][0]
    assert "vendor_series" not in mine_only


def lines_of(client, periods):
    body = {"granularity": "month", "split_by_vendor": True, "periods": periods}
    records = client.post(URL + "vendor/sales-comparison", body, format="json").json()["records"]
    return [[line["vendor_id"] for line in p["vendor_series"]] for p in records["periods"]]


def test_a_picked_vendor_gets_a_line_even_when_they_sold_nothing_and_both_periods_draw_the_same_vendors(world):
    admin, a = person("admin", "a@e.com"), person("user", "a1@e.com")
    vera, wes, quiet = person("supplier", "v@e.com"), person("supplier", "w@e.com"), person("supplier", "q@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    product(world, "Idle", quiet)
    place(world, a, [(mine, 1, "10")], when(2026, 3, 2), "C1")
    place(world, a, [(theirs, 1, "50")], when(2026, 3, 3), "C2")
    client = api(admin)

    march = {"from": "2026-03-01", "to": "2026-03-31"}
    picked = {**march, "filters": {"vendor_ids": [quiet.pk, vera.pk]}}
    assert lines_of(client, [picked]) == [[quiet.pk, vera.pk]]  # the quiet one is there, with zeros

    # none picked: the vendors that sold (the most first), then the first active ones, the same in both periods
    april = {"from": "2026-04-01", "to": "2026-04-30"}
    assert (
        lines_of(client, [march, april]) == [[wes.pk, vera.pk, quiet.pk]] * 2
    )  # the one who sold nothing makes up the numbers
    # nobody sold in the period: the first active vendors, so the legend is not empty
    assert lines_of(client, [{"from": "2025-01-01", "to": "2025-01-31"}]) == [[vera.pk, wes.pk, quiet.pk]]
    # one period picked: the other draws those too
    assert lines_of(client, [picked, april]) == [[quiet.pk, vera.pk], [quiet.pk, vera.pk]]


def test_with_no_vendors_picked_at_most_five_of_the_vendors_that_sold_are_drawn_the_biggest_first(world):
    admin, a = person("admin", "a@e.com"), person("user", "a1@e.com")
    for n in range(7):
        seller = person("supplier", f"s{n}@e.com")
        place(world, a, [(product(world, f"P{n}", seller), 1, str(10 + n))], when(2026, 3, 2), f"C{n}")
    lines = lines_of(api(admin), [{"from": "2026-03-01", "to": "2026-03-31"}])[0]
    sold = list(User.objects.filter(user_type="supplier").order_by("-id").values_list("pk", flat=True))
    assert lines == sold[:5]  # the dearer the item the more the vendor sold, and later vendors sold dearer items


def test_many_products_come_back_as_the_biggest_ten_and_others_and_two_with_one_name_stay_apart(world):
    admin, a = person("admin", "a@e.com"), person("user", "a1@e.com")
    vera = person("supplier", "v@e.com")
    made = [product(world, "Same name" if n >= 12 else f"P{n}", vera) for n in range(14)]
    place(world, a, [(p, 1, str(10 + n)) for n, p in enumerate(made)], when(2026, 3, 2), "C1")

    body = compare(api(admin), ("2026-03-01", "2026-03-31", {}))
    rows = body["records"]["periods"][0]["breakdowns"]["product"]
    assert len(rows) == 11 and rows[-1]["label"] == "Others"  # the ten biggest, then the other four together
    assert [r["label"] for r in rows[:2]] == ["Same name", "Same name"]  # two products, two rows
    assert rows[0]["sales"] == 23.0 and rows[-1]["sales"] == 10 + 11 + 12 + 13
    assert round(sum(r["sales"] for r in rows), 2) == body["records"]["periods"][0]["totals"]["total_sales"]
    assert sum(r["orders"] for r in rows[:-1]) == 10 * 1 and rows[-1]["orders"] == 1  # Others counts orders once
