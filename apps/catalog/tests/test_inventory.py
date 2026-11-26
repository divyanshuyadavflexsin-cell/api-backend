import json

import pytest

from apps.accounts.models import Role
from apps.catalog.models import (
    AttributeValue,
    AttributeValueDescription,
    ProductAttribute,
    ProductAttributeInventory,
    ProductAttributeInventoryImage,
    ProductInventoryValue,
)
from apps.vendors.models import Store, StoreStaff

from .test_attributes import api, attribute, make_user, value
from .test_products import make_product

pytestmark = pytest.mark.django_db


def add_value(world, attr, name, product):
    v = AttributeValue.objects.create(attribute=attr, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=attr, attribute_value=v, language=world["en"], attribute_value_name=name
    )
    ProductAttribute.objects.create(product=product, attribute=attr, attribute_value=v)
    return v


@pytest.fixture
def phone(world):
    """A product with Size (S, M) and Color (Red, Blue): four combinations."""
    product = make_product(world, "Phone", price="100", product_sku="PH")
    size, color = attribute(world, "Size"), attribute(world, "Color")
    values = {
        "S": add_value(world, size, "S", product),
        "M": add_value(world, size, "M", product),
        "Red": add_value(world, color, "Red", product),
        "Blue": add_value(world, color, "Blue", product),
    }
    return {"product": product, "size": size, "color": color, **values}


def line(phone, size, color, **over):
    return {
        "attributes": [
            {"attribute_id": phone["size"].pk, "attribute_value_id": phone[size].pk},
            {"attribute_id": phone["color"].pk, "attribute_value_id": phone[color].pk},
        ],
        "sku": f"PH-{size}-{color}",
        "price": "90",
        "quantity": 4,
        **over,
    }


def overview(client, phone):
    return client.get(f"/api/v1/product/inventory/list?product_id={phone['product'].pk}").json()


def test_the_server_builds_every_combination(phone):
    body = overview(api(make_user()), phone)
    assert body["product"]["product_name"] == "Phone" and len(body["combinations"]) == 4
    first = body["combinations"][0]
    assert [a["attribute_value_name"] for a in first["attributes"]] == ["S", "Red"]
    assert first["id"] is None and first["price"] == "100.00" and first["quantity"] is None
    assert first["sku"] == f"PH-{phone['S'].pk}-{phone['Red'].pk}"  # the suggested SKU


def test_saving_stores_the_whole_combination_and_loads_it_back(phone):
    client = api(make_user())
    body = {
        "product_id": phone["product"].pk,
        "inventories": [
            line(
                phone,
                "S",
                "Red",
                special_price="80",
                images=[{"image_name": "a.png", "dir_name": "uploads"}, {"image_name": "b.png", "dir_name": "uploads"}],
            )
        ],
    }
    assert client.post("/api/v1/product/inventory/manage", body, format="json").json()["status"] is True
    row = ProductAttributeInventory.objects.get()
    assert (row.sku, row.quantity, row.total_quantity, row.country_id, row.image_name) == ("PH-S-Red", 4, 4, 1, "a.png")
    assert {c.attribute_value_id for c in row.combination.all()} == {phone["S"].pk, phone["Red"].pk}
    assert list(ProductAttributeInventoryImage.objects.order_by("sort_order").values_list("image_name", flat=True)) == [
        "a.png",
        "b.png",
    ]

    saved = [c for c in overview(client, phone)["combinations"] if c["id"]]
    assert (
        len(saved) == 1
        and saved[0]["sku"] == "PH-S-Red"
        and saved[0]["special_price"] == "80.00"
        and saved[0]["quantity"] == 4
    )
    assert [i["image_name"] for i in saved[0]["images"]] == ["a.png", "b.png"]


def test_saving_again_updates_instead_of_duplicating(phone):
    client = api(make_user())
    pid = phone["product"].pk
    client.post(
        "/api/v1/product/inventory/manage", {"product_id": pid, "inventories": [line(phone, "S", "Red")]}, format="json"
    )
    row = ProductAttributeInventory.objects.get()
    changed = line(phone, "S", "Red", id=row.pk, quantity=9, status=0, images=[])
    client.post("/api/v1/product/inventory/manage", {"product_id": pid, "inventories": [changed]}, format="json")
    row.refresh_from_db()
    assert ProductAttributeInventory.objects.count() == 1 and (row.quantity, row.status) == (9, False)
    assert ProductInventoryValue.objects.filter(inventory=row).count() == 2


def test_an_old_row_is_matched_by_the_values_at_the_end_of_its_sku(phone, world):
    """Legacy rows hold only the first value and write the rest into the SKU."""
    sku = f"PH-{phone['M'].pk}-{phone['Blue'].pk}"
    ProductAttributeInventory.objects.create(
        product=phone["product"],
        attribute=phone["size"],
        attribute_value=phone["M"],
        sku=sku,
        price="70",
        quantity=3,
        country=world["india"],
    )
    found = [c for c in overview(api(make_user()), phone)["combinations"] if c["id"]]
    assert [(a["attribute_value_name"]) for a in found[0]["attributes"]] == ["M", "Blue"] and found[0]["quantity"] == 3


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"sku": ""}, "The sku field is required."),
        ({"price": ""}, "The price field is required."),
        ({"price": "x"}, "The price must be a number."),
        ({"quantity": -1}, "The quantity must be at least 0."),
        ({"quantity": ""}, "The quantity field is required."),
        ({"attributes": []}, "Each inventory line needs its attribute values."),
        ({"images": [{"image_name": str(i)} for i in range(6)]}, "At most 5 images are allowed."),
    ],
)
def test_refusals(phone, override, message):
    body = {"product_id": phone["product"].pk, "inventories": [{**line(phone, "S", "Red"), **override}]}
    assert api(make_user()).post("/api/v1/product/inventory/manage", body, format="json").json() == {
        "status": False,
        "message": message,
        "code": 200,
    }
    assert not ProductAttributeInventory.objects.exists()


def test_skus_must_be_unique_and_values_must_exist(phone):
    client = api(make_user())
    pid = phone["product"].pk
    twice = {"product_id": pid, "inventories": [line(phone, "S", "Red"), line(phone, "M", "Red", sku="PH-S-Red")]}
    assert (
        client.post("/api/v1/product/inventory/manage", twice, format="json").json()["message"]
        == "Each combination needs its own SKU."
    )
    ghost = line(phone, "S", "Red")
    ghost["attributes"][0]["attribute_value_id"] = 99999
    assert (
        client.post(
            "/api/v1/product/inventory/manage", {"product_id": pid, "inventories": [ghost]}, format="json"
        ).json()["message"]
        == "Attribute value 99999 not found."
    )
    client.post(
        "/api/v1/product/inventory/manage", {"product_id": pid, "inventories": [line(phone, "S", "Red")]}, format="json"
    )
    clash = {"product_id": pid, "inventories": [line(phone, "M", "Blue", sku="PH-S-Red")]}
    assert "already used" in client.post("/api/v1/product/inventory/manage", clash, format="json").json()["message"]


def test_too_many_combinations_are_refused(world):
    product = make_product(world, "Big")
    for n in range(3):
        a = attribute(world, f"A{n}")
        for k in range(9):  # 9 * 9 * 9 = 729
            add_value(world, a, f"v{n}{k}", product)
    body = api(make_user()).get(f"/api/v1/product/inventory/list?product_id={product.pk}").json()
    assert body["status"] is False and "729 combinations" in body["message"]


def test_only_products_the_user_may_see_and_permissions(phone, world):
    other = Store.objects.create(created_by=1)
    staff = make_user("staff", "st@example.com")
    staff.role = Role.objects.create(
        name="inv",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "EDIT", "is_checked": True}]}]
        ),
    ).pk
    staff.save()
    client = api(staff)
    body = {"product_id": phone["product"].pk, "inventories": [line(phone, "S", "Red")]}
    assert (
        client.post("/api/v1/product/inventory/manage", body, format="json").json()["message"] == "Product not found."
    )  # not their store
    assert (
        client.get(f"/api/v1/product/inventory/list?product_id={phone['product'].pk}").json()["message"]
        == "Product not found."
    )
    StoreStaff.objects.create(store=phone["product"].store, user=staff)
    assert client.post("/api/v1/product/inventory/manage", body, format="json").json()["status"] is True
    assert (
        api(make_user("user", "c@example.com"))
        .post("/api/v1/product/inventory/manage", body, format="json")
        .status_code
        == 403
    )
    assert other.pk


def test_the_product_list_shows_the_attributes_of_the_inventory_too(world):
    """A shoe's colours are chosen on the product, but its sizes only exist in the inventory lines (the old list
    showed both)."""
    from apps.catalog.models import ProductAttributeInventory, ProductInventoryValue

    from .test_products import make_product

    color, size = attribute(world, "Color"), attribute(world, "Size")
    red, blue = value(world, color, "Red"), value(world, color, "Blue")
    s36, s37 = value(world, size, "36"), value(world, size, "37")
    product = make_product(world, "Shoe")
    ProductAttribute.objects.create(product=product, attribute=color, attribute_value=red)
    for colour, sizes in ((red, (s36, s37)), (blue, (s36,))):
        inventory = ProductAttributeInventory.objects.create(
            product=product,
            attribute=color,
            attribute_value=colour,
            country=world["india"],
            price=1,
            quantity=1,
            total_quantity=1,
            created_at="2026-01-01T00:00:00Z",
        )
        for s in sizes:
            ProductInventoryValue.objects.create(inventory=inventory, attribute=size, attribute_value=s)
    rows = api(make_user()).get("/api/v1/product/list").json()["data"]
    attrs = [(a["attribute_name"], a["attribute_value"]["attribute_value_name"]) for a in rows[0]["attr"]]
    assert attrs == [("Color", "Red"), ("Color", "Blue"), ("Size", "36"), ("Size", "37")]  # each pair once
