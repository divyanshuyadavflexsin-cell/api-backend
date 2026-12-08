import json

import pytest

from apps.accounts.models import Role
from apps.catalog.models import (
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
)
from apps.vendors.models import Store, StoreAddress, StoreStaff

from .test_attributes import api, attribute, make_user
from .test_categories import category

pytestmark = pytest.mark.django_db


def make_product(world, name, store=None, country="india", created_by=1, **kw):
    store = store or Store.objects.create(created_by=1)
    StoreAddress.objects.get_or_create(store=store, language=world["en"], defaults={"store_name": f"{name} store"})
    p = Product.objects.create(store=store, country=world[country], created_by=created_by, **kw)
    ProductDescription.objects.create(
        product=p,
        language=world["es"],
        product_name=f"{name} es",
        featured_image_name="a.png",
        featured_dir_name="store_documents",
    )
    ProductDescription.objects.create(
        product=p,
        language=world["en"],
        product_name=name,
        featured_image_name="a.png",
        featured_dir_name="store_documents",
    )
    return p


def names(client, query=""):
    return [r["product_name"] for r in client.get(f"/api/v1/product/list?{query}").json()["data"]]


def test_list_has_the_old_envelope_and_the_fields_the_screen_uses(world):
    root = category(world, "Root")
    kid = category(world, "Kid", parent=root)
    p = make_product(world, "Phone", brand="Acme", gtin="123", mpn="M1", price="9.5")
    ProductCategoryMapping.objects.create(product=p, category=kid)
    ProductGallery.objects.create(product=p, image_name="g.png", dir_name="store_documents")
    attr = attribute(world, "Color")
    value = AttributeValue.objects.create(attribute=attr, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=attr, attribute_value=value, language=world["en"], attribute_value_name="Red"
    )
    ProductAttribute.objects.create(product=p, attribute=attr, attribute_value=value)

    body = api(make_user()).get("/api/v1/product/list").json()
    assert body["status"] is True and body["pagination"] == {
        "current_page": 1,
        "last_page": 1,
        "per_page": 10,
        "total": 1,
    }
    row = body["data"][0]
    assert (row["product_name"], row["brand"], row["gtin"], row["mpn"], row["price"]) == (
        "Phone",
        "Acme",
        "123",
        "M1",
        "9.50",
    )
    assert row["category_map"] == ["Root", "Kid"] and row["category_id"] == kid.pk
    assert row["attr"][0]["attribute_value"]["attribute_value_name"] == "Red"
    assert row["gallery"][0]["image_url"].endswith("/storage/store_documents/g.png")
    assert row["product_store"]["store_name"] == "Phone store"
    assert row["featured_image_url"].endswith("a.png")


def test_search_letter_sort_paging_and_country(world):
    make_product(world, "Banana", price="3")
    make_product(world, "Apple", price="1")
    make_product(world, "Other", country="panama")
    client = api(make_user())
    assert names(client, "orderby=product_name&orderto=asc") == ["Apple", "Banana"]
    assert names(client, "orderby=price&orderto=desc") == ["Banana", "Apple"]
    assert names(client, "alphabetic_search=B") == ["Banana"]
    assert names(client, "keyword=ppl") == ["Apple"]
    assert names(client, "keyword=Banana store") == ["Banana"]  # the store name is searched too
    assert names(client, "orderby=name;drop") == ["Apple", "Banana"]  # unknown column: newest first
    page = client.get("/api/v1/product/list?per_page=1&page=2").json()
    assert page["pagination"]["total"] == 2 and page["pagination"]["last_page"] == 2 and len(page["data"]) == 1
    assert client.get("/api/v1/product/list", HTTP_COUNTRY_ID="2").json()["data"][0]["product_name"] == "Other"


def test_a_name_in_another_language_is_the_fallback(world):
    p = Product.objects.create(store=Store.objects.create(created_by=1), country=world["india"], created_by=1)
    ProductDescription.objects.create(product=p, language=world["es"], product_name="Solo español")
    assert names(api(make_user())) == ["Solo español"]


def test_staff_and_vendors_only_see_their_own_products(world):
    mine, theirs = Store.objects.create(created_by=1), Store.objects.create(created_by=1)
    make_product(world, "At my store", store=mine)
    make_product(world, "Elsewhere", store=theirs)
    staff = make_user("staff", "st@example.com")
    StoreStaff.objects.create(store=mine, user=staff)
    vendor_owner = make_user("vendor", "su@example.com")
    make_product(world, "Made by vendor", created_by=vendor_owner.pk)
    own_store = Store.objects.create(created_by=vendor_owner.pk)
    make_product(world, "In vendor store", store=own_store)
    for who in (staff, vendor_owner):  # their roles must allow viewing
        who.role = Role.objects.create(
            name=f"r{who.pk}",
            permission=json.dumps(
                [
                    {
                        "name": "Product",
                        "is_checked": True,
                        "permission": [{"name": a, "is_checked": True} for a in ("VIEW", "DELETE")],
                    }
                ]
            ),
        ).pk
        who.save()
    assert names(api(staff)) == ["At my store"]
    assert sorted(names(api(vendor_owner))) == ["In vendor store", "Made by vendor"]
    assert len(names(api(make_user()))) == 4


def test_delete_is_a_soft_delete_limited_to_what_the_user_may_see(world):
    mine, theirs = Store.objects.create(created_by=1), Store.objects.create(created_by=1)
    a, b = make_product(world, "Mine", store=mine), make_product(world, "Theirs", store=theirs)
    staff = make_user("staff", "st@example.com")
    StoreStaff.objects.create(store=mine, user=staff)
    staff.role = Role.objects.create(
        name="del",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "DELETE", "is_checked": True}]}]
        ),
    ).pk
    staff.save()
    client = api(staff)
    assert client.delete(f"/api/v1/product/delete/{b.pk}").json() == {
        "status": False,
        "message": "Product not found.",
        "code": 200,
    }
    assert client.delete(f"/api/v1/product/delete/{a.pk}").json()["status"] is True
    a.refresh_from_db()
    assert a.is_deleted is True and Product.objects.filter(pk=b.pk, is_deleted=False).exists()
    assert client.delete(f"/api/v1/product/delete/{a.pk}").json()["message"] == "Product not found."


def test_permissions_are_enforced(world):
    p = make_product(world, "Phone")
    viewer = make_user("staff", "v@example.com")
    viewer.role = Role.objects.create(
        name="view",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "VIEW", "is_checked": True}]}]
        ),
    ).pk
    viewer.save()
    client = api(viewer)
    assert client.delete(f"/api/v1/product/delete/{p.pk}").status_code == 403
    assert api(make_user("user", "c@example.com")).get("/api/v1/product/list").status_code == 403


def test_the_list_can_be_narrowed_to_the_products_an_attribute_is_assigned_to(world):
    color, size = attribute(world, "Color"), attribute(world, "Size")
    value = AttributeValue.objects.create(attribute=color, country=world["india"])
    other = AttributeValue.objects.create(attribute=size, country=world["india"])
    red, blue, plain = (make_product(world, n) for n in ("Red", "Blue", "Plain"))
    ProductAttribute.objects.create(product=red, attribute=color, attribute_value=value)
    ProductAttribute.objects.create(product=blue, attribute=size, attribute_value=other)
    ProductAttribute.objects.create(product=plain, attribute=color, attribute_value=value, is_deleted=True)
    client = api(make_user())
    assert names(client, f"attribute_id={color.pk}") == ["Red"]  # not the size one, not the removed link
    assert names(client, f"attribute_id={size.pk}") == ["Blue"]
    assert sorted(names(client)) == ["Blue", "Plain", "Red"]
