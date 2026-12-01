import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.promotions.models import PromoCode, Recurrence, RecurringPromo
from apps.promotions.recurring import ids_in

from .test_promo_codes import api, make, product, vendor, world  # noqa: F401  (the same world and helpers)

pytestmark = pytest.mark.django_db
URL = "/api/v1/recurring-promos"
REC = "/api/v1/recurrences"


def body(items, **over):
    data = {
        "name": "Weekly deal",
        "start_date": "2030-01-01",
        "type": "percentage",
        "value": 10,
        "firsttype": "amount",
        "firstvalue": 5,
        "recurrence": [1, 2],
        "status": "active",
        "product_ids": [p.pk for p in items],
    }
    return {**data, **over}


def test_a_vendor_creates_lists_shows_edits_and_deletes_a_recurring_promo():
    boss = vendor("boss@example.com")
    tea = product(boss)
    client = api(boss)

    created = client.post(URL, body([tea]), format="json").json()
    assert created["status"] is True
    record = created["data"]
    saved = RecurringPromo.objects.get(pk=record["id"])
    assert saved.user_id == boss.pk and saved.recurrence == "1,2" and saved.status == "active"
    assert json.loads(saved.product_json) == {str(tea.store_id): [tea.pk]}  # grouped by the product's own store
    assert [r["title"] for r in record["recurrence_details"]] == ["Daily", "Weekly"]
    assert record["product_json"][0]["products"] == [
        {"product_id": tea.pk, "product_name": "Tea", "product_sku": "SKU1"}
    ]
    assert record["product_json"][0]["store_name"] == "Tea shop"
    assert record["vendor"]["vendor_id"] == boss.pk and record["vendor"]["user_type"] == "vendor"

    page = client.get(URL).json()
    assert page["paginate"] == [{"total_records": 1, "current_page_records": 1}]
    assert page["records"][0]["id"] == record["id"]
    assert client.get(f"{URL}/{record['id']}").json()["data"]["name"] == "Weekly deal"

    edited = client.put(f"{URL}/{record['id']}", {"name": "Renamed", "status": "inactive"}, format="json").json()
    assert edited["data"]["name"] == "Renamed" and edited["data"]["status"] == "inactive"
    assert edited["data"]["recurrence"] == "1,2" and edited["data"]["product_ids"] == [tea.pk]  # the rest is kept

    assert client.delete(f"{URL}/{record['id']}").json()["status"] is True
    assert not RecurringPromo.objects.exists()


def test_a_fixed_amount_is_saved_whichever_way_the_form_names_it():
    boss = vendor("boss@example.com")
    tea = product(boss)
    result = api(boss).post(URL, body([tea], type="fix", firsttype="fixed"), format="json").json()
    assert result["data"]["type"] == "amount" and result["data"]["firsttype"] == "amount"


def test_every_recurrence_can_be_chosen_at_once():
    boss = vendor("boss@example.com")
    result = api(boss).post(URL, body([product(boss)], recurrence=["all"]), format="json").json()
    assert result["data"]["recurrence_ids"] == [1, 2, 4, 10]


def test_who_sees_and_manages_which_recurring_promos():
    admin, one, two = make("admin", "admin@example.com"), vendor("one@example.com"), vendor("two@example.com")
    mine = api(one).post(URL, body([product(one, sku="A")], name="ONE"), format="json").json()["data"]["id"]
    api(two).post(URL, body([product(two, sku="B")], name="TWO"), format="json")
    names = lambda who: sorted(r["name"] for r in api(who).get(URL).json()["records"])  # noqa: E731
    assert names(admin) == ["ONE", "TWO"] and names(one) == ["ONE"] and names(two) == ["TWO"]
    rival = api(two)
    assert rival.get(f"{URL}/{mine}").json()["message"] == "Recurring promo not found."
    assert rival.put(f"{URL}/{mine}", {"name": "Hacked"}, format="json").json()["status"] is False
    assert rival.delete(f"{URL}/{mine}").json()["status"] is False
    assert RecurringPromo.objects.get(pk=mine).name == "ONE"
    # an admin can manage a vendor's (Laravel could not)
    assert api(admin).put(f"{URL}/{mine}", {"name": "By admin"}, format="json").json()["status"] is True


def test_only_the_users_own_products_can_be_used():
    one, two = vendor("one@example.com"), vendor("two@example.com")
    result = api(one).post(URL, body([product(two)]), format="json").json()
    assert result["message"] == "You can only use your own products in a promo code."
    assert not RecurringPromo.objects.exists()


@pytest.mark.parametrize(
    "change, message",
    [
        ({"name": ""}, "The name field is required."),
        ({"start_date": ""}, "The start date field is required."),
        ({"start_date": "soon"}, "The start date is not a valid date."),
        ({"type": "free"}, "The selected recurring purchase type is invalid."),
        ({"firsttype": ""}, "The selected starting recurring purchase type is invalid."),
        ({"value": ""}, "The value field is required."),
        ({"value": -1}, "The value must be at least 0."),
        ({"value": 101}, "A percentage cannot be more than 100."),
        ({"firstvalue": "x"}, "The starting value must be a number."),
        ({"recurrence": []}, "Select at least one recurrence."),
        ({"recurrence": [99]}, "Select at least one recurrence."),
        ({"product_ids": []}, "Select at least one product."),
    ],
)
def test_what_the_form_sends_is_checked(change, message):
    boss = vendor("boss@example.com")
    result = api(boss).post(URL, body([product(boss)], **change), format="json").json()
    assert result["status"] is False and result["message"] == message
    assert not RecurringPromo.objects.exists()


def test_a_recurrence_that_was_deleted_is_dropped_on_edit():
    boss = vendor("boss@example.com")
    client = api(boss)
    promo_id = client.post(URL, body([product(boss)]), format="json").json()["data"]["id"]
    Recurrence.objects.filter(pk=2).delete()
    assert client.get(f"{URL}/{promo_id}").json()["data"]["recurrence"] == "1"
    assert client.put(f"{URL}/{promo_id}", {"name": "x"}, format="json").json()["data"]["recurrence"] == "1"


def test_search_by_name_vendor_and_sorting():
    admin, one, two = make("admin", "admin@example.com"), vendor("one@example.com"), vendor("two@example.com")
    api(one).post(URL, body([product(one, sku="A")], name="Alpha"), format="json")
    api(two).post(URL, body([product(two, sku="B")], name="Beta"), format="json")
    client = api(admin)
    names = lambda params: [r["name"] for r in client.get(URL, params).json()["records"]]  # noqa: E731
    assert names({"keyword": "alp"}) == ["Alpha"]
    assert names({"keyword": "two@"}) == ["Beta"]  # by the vendor's email
    assert names({"keyword": two.first_name}) == ["Beta"] or names({"keyword": two.first_name}) == ["Alpha", "Beta"]
    assert names({"orderby": "name", "orderto": "asc"}) == ["Alpha", "Beta"]
    assert client.get(URL, {"orderby": "x;--"}).json()["status"] is True


def test_the_oldest_rows_hold_an_interval_text_instead_of_ids():
    assert ids_in("1,3,4,7") == [1, 3, 4, 7] and ids_in("2 weeks") == [3] and ids_in("3 months") == [6]
    assert ids_in([1, "2", 2, "x", 0]) == [1, 2] and ids_in("[4, 5]") == [4, 5] and ids_in(None) == []
    assert ids_in("[broken") == [] and ids_in(7) == [7] and ids_in(True) == []  # type: ignore[arg-type]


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
    person = vendor("p@example.com", actions)
    User.objects.filter(pk=person.pk).update(user_type="staff")
    person.refresh_from_db()
    mine = product(person, "Mine", "M")
    promo = RecurringPromo.objects.create(
        user=person, name="x", start_date="2030-01-01", value=1, type="percentage", firstvalue=1,
        firsttype="percentage", recurrence="1", product_json="{}",
    )  # fmt: skip
    client = api(person)
    allowed = lambda response: response.status_code != 403  # noqa: E731
    assert allowed(client.get(URL)) is can_view
    assert allowed(client.post(URL, body([mine]), format="json")) is can_add
    assert allowed(client.put(f"{URL}/{promo.pk}", {"name": "y"}, format="json")) is can_edit
    assert allowed(client.delete(f"{URL}/{promo.pk}")) is can_delete


def test_a_customer_and_a_signed_out_caller_are_refused():
    assert APIClient().get(URL).status_code == 401
    assert api(make("customer", "c@example.com")).get(URL).status_code == 403


# ------------------------------------------------------------------------------------------ the Recurrence page
def test_recurrences_are_listed_newest_first_but_the_choices_of_a_form_oldest_first_and_searched():
    boss = vendor("boss@example.com")
    client = api(boss)
    assert [r["title"] for r in client.get(REC).json()["records"]] == ["Fortnight plus", "Monthly", "Weekly", "Daily"]
    assert [r["title"] for r in client.get(REC, {"is_limit": 0}).json()["records"]][0] == "Daily"
    assert [r["title"] for r in client.get(REC, {"keyword": "week"}).json()["records"]] == ["Weekly"]
    assert [r["title"] for r in client.get(REC, {"is_limit": 0}).json()["data"]][0] == "Daily"


def test_only_an_admin_adds_changes_or_deletes_a_recurrence():
    admin, boss = make("admin", "admin@example.com"), vendor("boss@example.com")
    assert api(boss).post(REC, {"title": "Mine", "days": 5}, format="json").status_code == 403
    assert api(boss).put(f"{REC}/2", {"title": "Mine", "days": 5}, format="json").status_code == 403
    assert api(boss).delete(f"{REC}/2").status_code == 403
    client = api(admin)
    created = client.post(REC, {"title": "Every five", "days": 5}, format="json").json()
    assert created["status"] is True and created["data"]["days"] == 5
    new_id = created["data"]["id"]
    assert client.put(f"{REC}/{new_id}", {"title": "Every 5 days", "days": 6}, format="json").json()["status"] is True
    assert Recurrence.objects.get(pk=new_id).title == "Every 5 days"
    assert client.delete(f"{REC}/{new_id}").json()["status"] is True
    assert client.delete(f"{REC}/{new_id}").json()["message"] == "Recurrence not found."


@pytest.mark.parametrize(
    "change, message",
    [
        ({"title": " "}, "The title field is required."),
        ({"title": "weekly"}, "This title already exists."),
        ({"days": ""}, "The days field is required."),
        ({"days": 0}, "The days must be at least 1."),
        ({"days": 2.5}, "The days must be a whole number of at most 3650."),
        ({"days": 5000}, "The days must be a whole number of at most 3650."),
    ],
)
def test_a_recurrence_is_checked(change, message):
    result = api(make("admin", "admin@example.com")).post(REC, {"title": "New", "days": 5, **change}, format="json")
    assert result.json()["message"] == message


def test_a_recurrence_in_use_cannot_be_deleted_and_a_rename_follows_into_promo_codes():
    admin, boss = make("admin", "admin@example.com"), vendor("boss@example.com")
    tea = product(boss)
    api(boss).post(URL, body([tea], recurrence=[2]), format="json")
    client = api(admin)
    refused = client.delete(f"{REC}/2").json()
    assert refused["status"] is False and "1 recurring promo(s)" in refused["message"]
    PromoCode.objects.create(
        user=boss,
        name="c",
        coupon_code="C1",
        type="fixed",
        value=1,
        language_id=1,
        recurrence="Monthly",
        recurring_days=20,
    )
    assert "1 promo code(s)" in client.delete(f"{REC}/4").json()["message"]
    assert client.put(f"{REC}/4", {"title": "Every month", "days": 30}, format="json").json()["status"] is True
    assert PromoCode.objects.get(coupon_code="C1").recurrence == "Every month"  # the code kept its recurrence
    shorter = client.put(f"{REC}/4", {"title": "Every month", "days": 10}, format="json").json()
    assert shorter["status"] is False and "longer than 10 days" in shorter["message"]


def test_rows_saved_by_laravel_with_the_products_encoded_twice_are_read():
    boss = vendor("boss@example.com")
    tea = product(boss)
    twice = json.dumps(json.dumps({str(tea.store_id): [tea.pk]}))
    promo = RecurringPromo.objects.create(
        user=boss, name="old", start_date="2030-01-01", value=1, type="percentage", firstvalue=1,
        firsttype="percentage", recurrence="1,3", product_json=twice,
    )  # fmt: skip
    record = api(boss).get(f"{URL}/{promo.pk}").json()["data"]
    assert record["product_ids"] == [tea.pk] and record["product_json"][0]["products"][0]["product_name"] == "Tea"
    kept = api(boss).put(f"{URL}/{promo.pk}", {"name": "renamed"}, format="json").json()["data"]
    assert kept["product_ids"] == [tea.pk]  # saving again keeps the products
    assert json.loads(RecurringPromo.objects.get(pk=promo.pk).product_json) == {str(tea.store_id): [tea.pk]}
