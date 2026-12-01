import json
from datetime import date, timedelta

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.catalog.models import Product, ProductDescription
from apps.locations.models import Country, Language
from apps.promotions.models import PromoCode, PromoCodeProduct, Recurrence
from apps.promotions.schedules import add_months, next_schedules
from apps.vendors.models import Store, StoreAddress

pytestmark = pytest.mark.django_db
URL = "/api/v1/promo-codes"


@pytest.fixture(autouse=True)
def world(db):
    Country.objects.create(id=1, name="India")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    for pk, title, days in ((1, "Daily", 1), (2, "Weekly", 7), (4, "Monthly", 30), (10, "Fortnight plus", 20)):
        Recurrence.objects.create(id=pk, title=title, days=days)
    with connection.cursor() as cursor:  # rows made with chosen ids leave the id counter behind
        cursor.execute("SELECT setval(pg_get_serial_sequence('recurrences', 'id'), 100)")


def make(user_type, email, role=None):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=email[:3], last_name="Z", country_id=1, role=role
    )


def api(who):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def vendor(email, actions=("VIEW", "ADD", "EDIT", "DELETE")):
    perms = [
        {
            "name": n,
            "is_checked": n == "Promo Code",
            "permission": [{"name": a, "is_checked": n == "Promo Code" and a in actions} for a in acts],
        }
        for n, acts in OTHER_MODULES.items()
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(perms))
    return make("supplier", email, role=role.pk)


def product(owner, name="Tea", sku="SKU1"):
    store = Store.objects.create(created_by=owner.pk, country_id=1, increment_id=f"i-{owner.pk}-{name}")
    StoreAddress.objects.create(store=store, language_id=1, store_name=f"{name} shop", country_id=1)
    item = Product.objects.create(store=store, created_by=owner.pk, country_id=1, product_sku=sku)
    ProductDescription.objects.create(product=item, language_id=1, product_name=name)
    return item


def body(items, **over):
    data = {
        "name": "Spring",
        "coupon_code": "SPRING10",
        "description": "ten off",
        "type": "percentage",
        "value": 10,
        "max_value": 50,
        "start_date": "2030-01-01",
        "end_date": "2030-12-31",
        "recurrence": "Weekly",
        "recurring_days": 3,
        "status": True,
        "product_ids": [p.pk for p in items],
    }
    return {**data, **over}


def test_a_vendor_creates_lists_shows_edits_and_deletes_their_promo_code():
    boss = vendor("boss@example.com")
    tea = product(boss)
    client = api(boss)

    created = client.post(URL, body([tea]), format="json").json()
    assert created["status"] is True and created["data"]["coupon_code"] == "SPRING10"
    promo_id = created["data"]["id"]
    saved = PromoCode.objects.get(pk=promo_id)
    assert saved.user_id == boss.pk and saved.type == "percentage" and float(saved.value) == 10
    assert list(PromoCodeProduct.objects.filter(promo_code=saved).values_list("product_id", flat=True)) == [tea.pk]

    page = client.get(URL).json()
    row = page["records"][0]
    assert page["paginate"] == [{"total_records": 1, "current_page_records": 1}]
    assert row["products"] == [
        {"id": tea.pk, "product_id": tea.pk, "sku": "SKU1", "product_name": "Tea", "store_id": tea.store_id,
         "store_name": "Tea shop"}
    ]  # fmt: skip
    assert row["next_schedules"][0]["start"] == "2030-01-01 00:00:00"
    assert row["next_schedules"][0]["end"] == "2030-01-03 23:59:59"

    assert client.get(f"{URL}/{promo_id}").json()["data"]["name"] == "Spring"
    edited = client.put(f"{URL}/{promo_id}", {"name": "Summer", "status": False}, format="json").json()
    assert edited["status"] is True and edited["data"]["name"] == "Summer" and edited["data"]["status"] is False
    assert edited["data"]["coupon_code"] == "SPRING10"  # what the form left out keeps its value

    assert client.delete(f"{URL}/{promo_id}").json()["status"] is True
    assert not PromoCode.objects.exists() and not PromoCodeProduct.objects.exists()


def test_who_sees_which_promo_codes():
    admin, one, two = make("admin", "admin@example.com"), vendor("one@example.com"), vendor("two@example.com")
    api(one).post(URL, body([product(one, sku="A")], coupon_code="ONE"), format="json")
    api(two).post(URL, body([product(two, sku="B")], coupon_code="TWO"), format="json")
    codes = lambda who: sorted(r["coupon_code"] for r in api(who).get(URL).json()["records"])  # noqa: E731
    assert codes(admin) == ["ONE", "TWO"] and codes(one) == ["ONE"] and codes(two) == ["TWO"]


def test_a_vendor_cannot_read_change_or_delete_another_vendors_promo_code():
    one, two = vendor("one@example.com"), vendor("two@example.com")
    promo_id = api(one).post(URL, body([product(one)]), format="json").json()["data"]["id"]
    rival = api(two)
    assert rival.get(f"{URL}/{promo_id}").json()["message"] == "Promo code not found."
    assert rival.put(f"{URL}/{promo_id}", {"name": "Hacked"}, format="json").json()["status"] is False
    assert rival.delete(f"{URL}/{promo_id}").json()["status"] is False
    assert PromoCode.objects.get(pk=promo_id).name == "Spring"


def test_a_promo_code_only_holds_products_the_user_may_use():
    one, two = vendor("one@example.com"), vendor("two@example.com")
    theirs = product(two, sku="B")
    refused = api(one).post(URL, body([theirs]), format="json").json()
    assert refused == {"status": False, "message": "You can only use your own products in a promo code.", "code": 200}
    assert not PromoCode.objects.exists()
    assert api(make("admin", "admin@example.com")).post(URL, body([theirs]), format="json").json()["status"] is True


def test_a_deleted_product_is_dropped_on_edit_but_an_empty_list_is_refused():
    boss = vendor("boss@example.com")
    tea, jam = product(boss, "Tea", "A"), product(boss, "Jam", "B")
    client = api(boss)
    promo_id = client.post(URL, body([tea, jam]), format="json").json()["data"]["id"]
    Product.objects.filter(pk=jam.pk).update(is_deleted=True)
    kept = client.put(f"{URL}/{promo_id}", {"product_ids": [tea.pk, jam.pk]}, format="json").json()
    assert kept["data"]["product_ids"] == [tea.pk]
    assert client.put(f"{URL}/{promo_id}", {"product_ids": []}, format="json").json()["message"] == (
        "Select at least one product."
    )


@pytest.mark.parametrize(
    "change, message",
    [
        ({"name": " "}, "The name field is required."),
        ({"coupon_code": ""}, "The coupon code field is required."),
        ({"type": "free"}, "The selected type is invalid."),
        ({"value": "abc"}, "The value must be a number."),
        ({"value": 0}, "The value must be at least 0.01."),
        ({"value": 150}, "A percentage cannot be more than 100."),
        ({"max_value": 0}, "The max amount must be at least 1."),
        ({"max_frequency": 1.5}, "The max frequency must be a whole number."),
        ({"end_date": "2029-01-01"}, "The end date must be a date after or equal to the start date."),
        ({"start_date": "yesterday"}, "The start date is not a valid date."),
        ({"recurrence": "Sometimes"}, "The selected recurrence is invalid."),
        ({"recurring_days": 8}, "The recurring days cannot be more than 7 for Weekly."),
        ({"product_ids": "1"}, "The product ids field is required."),
        ({"product_ids": ["x"]}, "The product ids must be whole numbers."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    boss = vendor("boss@example.com")
    result = api(boss).post(URL, body([product(boss)], **change), format="json").json()
    assert result["status"] is False and result["message"] == message
    assert not PromoCode.objects.exists()


def test_a_coupon_code_is_used_once_whatever_its_case_and_fixed_codes_have_no_cap_and_daily_no_window():
    boss = vendor("boss@example.com")
    tea = product(boss)
    client = api(boss)
    first = client.post(
        URL, body([tea], type="fixed", value=5, max_value=99, recurrence="daily", recurring_days=4), format="json"
    ).json()
    assert first["data"]["max_value"] is None and first["data"]["recurring_days"] is None
    assert first["data"]["recurrence"] == "Daily" and first["data"]["type"] == "fixed"
    again = client.post(URL, body([tea], coupon_code="spring10"), format="json").json()
    assert again["message"] == "The coupon code has already been taken."
    other = client.post(URL, body([tea], coupon_code="OTHER", type="fix", max_frequency="infinite"), format="json")
    assert other.json()["data"]["type"] == "fixed" and other.json()["data"]["max_frequency"] is None


def test_search_sort_and_paging():
    boss = vendor("boss@example.com")
    tea = product(boss)
    client = api(boss)
    for name, code in (("Alpha", "AAA"), ("Beta", "BBB"), ("Gamma", "GGG")):
        client.post(URL, body([tea], name=name, coupon_code=code), format="json")
    names = lambda params: [r["name"] for r in client.get(URL, params).json()["records"]]  # noqa: E731
    assert names({"keyword": "bbb"}) == ["Beta"] and names({"keyword": "ten off"}) == ["Gamma", "Beta", "Alpha"]
    assert names({"orderby": "name", "orderto": "asc", "per_page": 2}) == ["Alpha", "Beta"]
    assert names({"orderby": "name", "orderto": "asc", "per_page": 2, "page": 2}) == ["Gamma"]
    assert client.get(URL, {"orderby": "password;--"}).json()["status"] is True


@pytest.mark.parametrize(
    "actions, can_view, can_add, can_edit, can_delete",
    [
        ((), False, False, False, False),
        (("VIEW",), True, False, False, False),
        (("ADD",), False, True, False, False),
        (("EDIT",), False, False, True, False),
        (("DELETE",), False, False, False, True),
    ],
)
def test_each_action_needs_its_own_permission(actions, can_view, can_add, can_edit, can_delete):
    owner = vendor("owner@example.com")
    tea = product(owner)
    promo_id = api(owner).post(URL, body([tea]), format="json").json()["data"]["id"]
    person = vendor("p@example.com", actions)
    User.objects.filter(pk=person.pk).update(user_type="staff")
    person.refresh_from_db()
    PromoCode.objects.filter(pk=promo_id).update(user_id=person.pk)  # the person's own, so only permission is tested
    tea_for_person = product(person, "Mine", "M")
    client = api(person)
    status = lambda response: response.status_code != 403  # noqa: E731
    assert status(client.get(URL)) is can_view
    assert status(client.post(URL, body([tea_for_person], coupon_code="NEW"), format="json")) is can_add
    assert status(client.put(f"{URL}/{promo_id}", {"name": "x"}, format="json")) is can_edit
    assert status(client.delete(f"{URL}/{promo_id}")) is can_delete


def test_a_customer_and_a_signed_out_caller_are_refused():
    assert APIClient().get(URL).status_code == 401
    customer = make("customer", "c@example.com")
    assert api(customer).get(URL).status_code == 403
    assert api(customer).get("/api/v1/recurrences").status_code == 403


def test_the_recurrence_choices():
    boss = vendor("boss@example.com")
    titles = [r["title"] for r in api(boss).get("/api/v1/recurrences", {"is_limit": 0}).json()["data"]]
    assert titles == ["Daily", "Weekly", "Monthly", "Fortnight plus"]


def test_schedules_step_by_the_recurrence_and_stop_at_the_end_date():
    start, today = date(2030, 1, 31), date(2029, 1, 1)
    promo = PromoCode(start_date=None, recurrence="Monthly", recurring_days=2)
    assert next_schedules(promo, {}, today) == []
    from django.utils import timezone

    promo.start_date = timezone.make_aware(timezone.datetime(2030, 1, 31))
    promo.end_date = timezone.make_aware(timezone.datetime(2030, 3, 31))
    got = next_schedules(promo, {}, today)
    assert [s["start"][:10] for s in got] == ["2030-01-31", "2030-02-28", "2030-03-31"]  # a 31st becomes the 28th
    assert got[-1]["end"][:10] == "2030-03-31"  # the window is cut at the end date
    assert add_months(start, 1) == date(2030, 2, 28) and add_months(date(2030, 11, 5), 3) == date(2031, 2, 5)
    promo.recurrence, promo.recurring_days, promo.end_date = "Fortnight plus", 1, None
    got = next_schedules(promo, {"fortnight plus": 20}, today, count=2)
    assert got[1]["start"][:10] == str(date(2030, 1, 31) + timedelta(days=20))  # a custom one steps by its days
    promo.recurrence = "Unknown"
    assert next_schedules(promo, {}, today) == []
