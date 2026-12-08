import json

import pytest

from apps.accounts.models import Role
from apps.catalog.models import Category, ProductAttribute, ProductAttributeLink
from apps.vendors.models import Store, StoreStaff

from .test_attributes import api, attribute, make_user, value
from .test_products import make_product

pytestmark = pytest.mark.django_db
SEARCH = "/api/v1/product/attribute/products/search"
ADD = "/api/v1/product/attribute/products/add"
REMOVE = "/api/v1/product/attribute/products/remove"


def with_role(user, **modules):
    user.role = Role.objects.create(
        name=f"r{user.pk}",
        permission=json.dumps(
            [
                {"name": m, "is_checked": True, "permission": [{"name": a, "is_checked": True} for a in actions]}
                for m, actions in modules.items()
            ]
        ),
    ).pk
    user.save()
    return user


def test_search_marks_the_products_the_attribute_is_already_on(world):
    color = attribute(world, "Color")
    red = make_product(world, "Red Shirt")
    make_product(world, "Plain Shirt")
    ProductAttribute.objects.create(product=red, attribute=color, attribute_value=value(world, color, "Red"))
    body = api(make_user()).get(f"{SEARCH}?attribute_id={color.pk}&keyword=shirt").json()
    marks = {r["product_name"]: r["already_added"] for r in body["records"]}
    assert marks == {"Red Shirt": True, "Plain Shirt": False}
    assert body["records"][0]["product_store"] is not None  # what the dropdown rows show


def test_adding_puts_the_attribute_on_the_product_and_it_lists_there_and_in_the_product_form(world):
    color = attribute(world, "Color")
    value(world, color, "Red")
    product = make_product(world, "Hat")
    client = api(make_user())
    assert client.post(ADD, {"attribute_id": color.pk, "product_id": product.pk}, format="json").json()["status"]
    assert ProductAttributeLink.objects.filter(product=product, attribute=color).exists()
    again = client.post(ADD, {"attribute_id": color.pk, "product_id": product.pk}, format="json").json()
    assert again["status"] is False and "already" in again["message"]  # not twice
    listed = client.get(f"/api/v1/product/list?attribute_id={color.pk}").json()["data"]
    assert [p["product_name"] for p in listed] == ["Hat"]
    # Step 3 of the product form: the attribute is offered with its values, though the category never had it
    root = Category.objects.create(country=world["india"])
    form = client.post(
        "/api/v1/category/attributes", {"category_id": root.pk, "product_id": product.pk}, format="json"
    ).json()
    shown = [a["attribute_name"] for a in form["records"]]
    assert shown == ["Color"]


def test_removing_takes_the_assignment_and_the_picked_values_off(world):
    color = attribute(world, "Color")
    product = make_product(world, "Hat")
    ProductAttributeLink.objects.create(product=product, attribute=color)
    ProductAttribute.objects.create(product=product, attribute=color, attribute_value=value(world, color, "Red"))
    client = api(make_user())
    assert client.post(REMOVE, {"attribute_id": color.pk, "product_id": product.pk}, format="json").json()["status"]
    assert not ProductAttributeLink.objects.exists() and not ProductAttribute.objects.exists()
    assert client.get(f"/api/v1/product/list?attribute_id={color.pk}").json()["data"] == []


def test_only_products_the_user_may_see_and_attributes_of_the_country_can_be_used(world):
    color, foreign = attribute(world, "Color"), attribute(world, "Foreign", country="panama")
    mine, theirs = Store.objects.create(created_by=1), Store.objects.create(created_by=1)
    own, other = make_product(world, "Own", store=mine), make_product(world, "Other", store=theirs)
    staff = with_role(
        make_user("staff", "st@example.com"), **{"Product Attribute": ["EDIT"], "Product": ["VIEW", "EDIT"]}
    )
    StoreStaff.objects.create(store=mine, user=staff)
    client = api(staff)
    assert client.post(ADD, {"attribute_id": color.pk, "product_id": own.pk}, format="json").json()["status"]
    refused = client.post(ADD, {"attribute_id": color.pk, "product_id": other.pk}, format="json").json()
    assert refused == {"status": False, "message": "Product not found.", "code": 200}
    assert client.post(ADD, {"attribute_id": foreign.pk, "product_id": own.pk}, format="json").json()["message"] == (
        "Product attribute not found."
    )
    assert (
        client.post(REMOVE, {"attribute_id": color.pk, "product_id": other.pk}, format="json").json()["status"] is False
    )
    seen = [r["product_name"] for r in client.get(f"{SEARCH}?attribute_id={color.pk}&keyword=o").json()["records"]]
    assert seen == ["Own"]  # the other store's product is not even offered


def test_each_action_needs_its_own_permissions_on_both_modules(world):
    color = attribute(world, "Color")
    product = make_product(world, "Hat")
    body = {"attribute_id": color.pk, "product_id": product.pk}
    cases = [
        ({"Product Attribute": ["EDIT"]}, 403),  # may edit attributes but not touch products
        ({"Product": ["VIEW", "EDIT"]}, 403),  # may edit products but not attributes
        ({"Product Attribute": ["VIEW"], "Product": ["EDIT"]}, 403),
    ]
    for i, (modules, status) in enumerate(cases):
        client = api(with_role(make_user("vendor", f"v{i}@example.com"), **modules))
        assert client.post(ADD, body, format="json").status_code == status
        assert client.post(REMOVE, body, format="json").status_code == status
    assert not ProductAttributeLink.objects.exists()
    # searching needs Product VIEW as well as Product Attribute EDIT
    only_edit = api(with_role(make_user("vendor", "e@example.com"), **{"Product Attribute": ["EDIT"]}))
    assert only_edit.get(f"{SEARCH}?attribute_id={color.pk}").status_code == 403
    both = api(with_role(make_user("vendor", "b@example.com"), **{"Product Attribute": ["EDIT"], "Product": ["VIEW"]}))
    assert both.get(f"{SEARCH}?attribute_id={color.pk}").status_code == 200
    assert api().post(ADD, body, format="json").status_code == 401
    assert api(make_user("user", "cu@example.com")).post(ADD, body, format="json").status_code == 403


def test_search_lists_nothing_until_something_is_typed_and_never_a_large_page(world):
    color = attribute(world, "Color")
    for i in range(25):
        make_product(world, f"Shirt {i}")
    client = api(make_user())
    for query in ("", "&keyword=", "&keyword=%20%20"):
        assert client.get(f"{SEARCH}?attribute_id={color.pk}{query}").json()["records"] == []
    typed = client.get(f"{SEARCH}?attribute_id={color.pk}&keyword=shirt&per_page=500").json()
    assert len(typed["records"]) == 20  # capped, however many are asked for


def test_several_products_are_added_at_once_all_or_nothing(world):
    color = attribute(world, "Color")
    mine, theirs = Store.objects.create(created_by=1), Store.objects.create(created_by=1)
    a, b, other = (
        make_product(world, "A", store=mine),
        make_product(world, "B", store=mine),
        make_product(world, "C", store=theirs),
    )
    staff = with_role(make_user("staff", "st2@example.com"), **{"Product Attribute": ["EDIT"], "Product": ["EDIT"]})
    StoreStaff.objects.create(store=mine, user=staff)
    client = api(staff)
    body = client.post(ADD, {"attribute_id": color.pk, "product_ids": [a.pk, b.pk]}, format="json").json()
    assert body["status"] is True and body["message"] == "2 products added to the attribute."
    assert ProductAttributeLink.objects.count() == 2
    again = client.post(ADD, {"attribute_id": color.pk, "product_ids": [a.pk, b.pk]}, format="json").json()
    assert again["status"] is False  # nothing new
    # one product the user may not see refuses the whole request, and nothing is written
    ProductAttributeLink.objects.all().delete()
    refused = client.post(ADD, {"attribute_id": color.pk, "product_ids": [a.pk, other.pk]}, format="json").json()
    assert refused["message"] == "Product not found." and not ProductAttributeLink.objects.exists()
    too_many = client.post(ADD, {"attribute_id": color.pk, "product_ids": list(range(1, 102))}, format="json").json()
    assert too_many["status"] is False and not ProductAttributeLink.objects.exists()
