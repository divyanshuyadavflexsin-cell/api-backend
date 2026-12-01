import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Category, CategoryDescription
from apps.dashboard.tests.test_dashboard import person, product
from apps.locations.models import District, State, Township
from apps.orders.tests.test_orders import api, order

pytestmark = pytest.mark.django_db
URL = "/api/v1/"


def test_customers_and_products_are_only_the_ones_the_user_may_see(world):
    admin, vera, wes = person("admin", "a@e.com"), person("supplier", "v@e.com"), person("supplier", "w@e.com")
    ann = User.objects.create(email="ann@e.com", first_name="Ann", last_name="A", user_type="user", status=1)
    bob = User.objects.create(email="bob@e.com", first_name="Bob", last_name="B", user_type="user", status=1)
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    order(world, ann, [(mine, 1, "10")], code="L1")
    order(world, bob, [(theirs, 1, "10")], code="L2")

    everyone = api(admin).post(URL + "admin/vendor/customers", {}, format="json").json()["records"]
    assert [c["email"] for c in everyone] == ["ann@e.com", "bob@e.com"]
    of_wes = api(admin).post(URL + "admin/vendor/customers", {"vendor_ids": [wes.pk]}, format="json").json()
    assert [c["email"] for c in of_wes["records"]] == ["bob@e.com"]
    found = api(admin).post(URL + "admin/vendor/customers", {"keyword": "ann"}, format="json").json()["records"]
    assert [c["email"] for c in found] == ["ann@e.com"]
    # a vendor sees only the people who bought from them
    mine_only = api(vera).post(URL + "admin/vendor/customers", {}, format="json").json()["records"]
    assert [c["email"] for c in mine_only] == ["ann@e.com"]

    products = api(vera).get(URL + "vendor/products").json()["records"]
    assert [p["product_name"] for p in products] == ["Mine"]
    all_products = api(admin).get(URL + "vendor/products").json()["records"]
    assert {p["product_name"] for p in all_products} == {"Mine", "Theirs"}
    by_vendor = api(admin).get(URL + f"vendor/products?vendor_ids={wes.pk}").json()["records"]
    assert [p["product_name"] for p in by_vendor] == ["Theirs"]


def test_districts_townships_subcategories_and_demographic_options(world):
    admin = person("admin", "a@e.com")
    state = State.objects.create(name="S", country=world["india"])
    district = District.objects.create(name="Bravo", country=world["india"], state=state)
    District.objects.create(name="Alpha", country=world["india"], state=state)
    Township.objects.create(name="T2", country=world["india"], district=district, updated_at=timezone.now())
    Township.objects.create(name="T1", country=world["india"], district=district, updated_at=timezone.now())
    top = Category.objects.create(country=world["india"])
    sub = Category.objects.create(country=world["india"], parent=top)
    CategoryDescription.objects.create(category=sub, language=world["en"], category_name="Shirts")
    User.objects.create(email="m@e.com", user_type="user", status=1, country_id=1, gender="Male")
    User.objects.create(email="f@e.com", user_type="user", status=1, country_id=1, gender="female")
    User.objects.create(email="x@e.com", user_type="user", status=1, country_id=1, gender="")
    client = api(admin)

    assert [d["name"] for d in client.get(URL + "get-districts-by-country").json()["records"]] == ["Alpha", "Bravo"]
    towns = client.get(URL + f"get-townships-by-district?district_id={district.pk}").json()["records"]
    assert [t["name"] for t in towns] == ["T1", "T2"]
    assert client.get(URL + "get-townships-by-district").json()["records"] == []
    subs = client.get(URL + f"get-subcategories?category_id={top.pk}").json()["records"]
    assert subs == [{"id": sub.pk, "category_name": "Shirts"}]
    assert client.get(URL + "get-subcategories").json()["records"] == []  # the top level has no description here
    CategoryDescription.objects.create(category=top, language=world["en"], category_name="Clothes")
    assert client.get(URL + "get-subcategories").json()["records"] == [{"id": top.pk, "category_name": "Clothes"}]
    assert client.get(URL + "get-subcategories?category_id=abc").json()["records"] == []
    options = client.get(URL + "vendor/customer-age-gender").json()["records"]
    assert options["age_groups"][0] == "18-25" and options["genders"] == ["female", "male"]


def test_the_lookups_need_the_dashboard_permission(world):
    nobody = api(person("supplier", "n@e.com", actions=()))
    for path in ("vendor/products", "get-districts-by-country", "vendor/customer-age-gender", "get-subcategories"):
        assert nobody.get(URL + path).json()["status"] is False
    assert nobody.post(URL + "admin/vendor/customers", {}, format="json").json()["status"] is False
