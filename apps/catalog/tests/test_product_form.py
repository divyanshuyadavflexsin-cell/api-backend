import json
from decimal import Decimal

import pytest

from apps.accounts.models import Role
from apps.catalog.models import (
    AttributeValue,
    AttributeValueDescription,
    CategoryAttribute,
    Product,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
)
from apps.catalog.product_services import special_price
from apps.payments.models import Discount
from apps.vendors.models import Store, StoreAddress, StoreStaff

from .test_attributes import api, attribute, make_user
from .test_categories import category

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop(world):
    """A store, a category, an attribute with two values, and the two discount types."""
    store = Store.objects.create(created_by=1, country=world["india"])
    StoreAddress.objects.create(store=store, language=world["en"], store_name="Main store")
    cat = category(world, "Phones")
    color = attribute(world, "Color")
    values = []
    for name in ("Red", "Blue"):
        v = AttributeValue.objects.create(attribute=color, country=world["india"])
        AttributeValueDescription.objects.create(
            attribute=color, attribute_value=v, language=world["en"], attribute_value_name=name
        )
        values.append(v)
    CategoryAttribute.objects.create(category=cat, attribute=color)
    percent = Discount.objects.create(discount_type="Percent", language=world["en"])
    fixed = Discount.objects.create(discount_type="Fix", language=world["en"])
    return {"store": store, "category": cat, "color": color, "values": values, "percent": percent, "fixed": fixed}


def form(shop, **over):
    return {
        "store_id": shop["store"].pk,
        "category_id": shop["category"].pk,
        "product_name": "Phone X",
        "product_sku": "SKU-1",
        "gtin": "123",
        "mpn": "M1",
        "brand": "Acme",
        "price": "100",
        "quantity": 5,
        "total_quantity": 10,
        "product_description": "A phone",
        "featured_image_name": "a.png",
        "featured_dir_name": "uploads",
        "image_name": ["a.png", "b.png"],
        "product_keyword": ["phone", "smart"],
        "product_attribute": [{"attribute_id": shop["color"].pk, "attribute_value_id": shop["values"][0].pk}],
        **over,
    }


def test_special_price_follows_the_discount_type(shop):
    price = Decimal("200")
    assert special_price(price, 10, shop["percent"].pk) == Decimal("180.00")  # Laravel took 10 off, not 10%
    assert special_price(price, 50, shop["fixed"].pk) == Decimal("150.00")
    assert special_price(price, 500, shop["fixed"].pk) == Decimal("0.00")  # never negative
    assert special_price(price, None, None) == price and special_price(price, 10, None) == price


def test_create_stores_everything(shop):
    admin = make_user()
    res = (
        api(admin)
        .post("/api/v1/product/create", form(shop, discount=10, discount_type=shop["percent"].pk), format="json")
        .json()
    )
    assert res == {"status": True, "message": "Product has been created successfully.", "code": 200}
    p = Product.objects.get()
    assert (p.created_by, p.country_id, p.store_id, p.quantity, p.total_quantity) == (
        admin.pk,
        1,
        shop["store"].pk,
        5,
        10,
    )
    assert p.special_price == 90.0 and p.price == Decimal("100")
    assert ProductDescription.objects.filter(product=p).count() == 2
    en = ProductDescription.objects.get(product=p, language__language_code="en")
    assert en.slug == f"{p.pk}-phone-x" and en.product_keyword == "phone,smart" and en.featured_dir_name == "uploads"
    assert list(ProductGallery.objects.filter(product=p).values_list("image_name", flat=True)) == ["a.png", "b.png"]
    assert ProductCategoryMapping.objects.get(product=p).category_id == shop["category"].pk
    assert list(ProductAttribute.objects.filter(product=p).values_list("attribute_value_id", flat=True)) == [
        shop["values"][0].pk
    ]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"product_name": ""}, "The product name field is required."),
        ({"product_sku": ""}, "The product sku field is required."),
        ({"category_id": ""}, "The category id field is required."),
        ({"image_name": []}, "The image name field is required."),
        ({"price": "abc"}, "The price must be a number."),
        ({"price": "-1"}, "The price must be at least 0."),
        ({"quantity": "x"}, "The quantity must be a whole number."),
        ({"store_id": 999}, "The selected store was not found."),
        ({"category_id": 999}, "The selected category was not found."),
        (
            {"product_attribute": [{"attribute_id": 1, "attribute_value_id": 999}]},
            "One of the selected attribute values does not exist.",
        ),
    ],
)
def test_create_refusals(shop, override, message):
    res = api(make_user()).post("/api/v1/product/create", form(shop, **override), format="json").json()
    assert res == {"status": False, "message": message, "code": 200}
    assert Product.objects.count() == 0  # nothing half saved


def test_staff_can_only_add_to_their_stores(shop, world):
    other = Store.objects.create(created_by=1, country=world["india"])
    staff = make_user("staff", "st@example.com")
    StoreStaff.objects.create(store=shop["store"], user=staff)
    staff.role = Role.objects.create(
        name="add",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "ADD", "is_checked": True}]}]
        ),
    ).pk
    staff.save()
    client = api(staff)
    assert (
        client.post("/api/v1/product/create", form(shop, store_id=other.pk), format="json").json()["message"]
        == "You cannot add products to this store."
    )
    assert client.post("/api/v1/product/create", form(shop), format="json").json()["status"] is True


def test_update_replaces_gallery_and_attributes_and_keeps_status_and_country(shop, world):
    client = api(make_user())
    client.post("/api/v1/product/create", form(shop), format="json")
    p = Product.objects.get()
    Product.objects.filter(pk=p.pk).update(status=False, country=world["panama"])
    body = form(
        shop,
        product_name="Phone Y",
        image_name=["c.png"],
        featured_image_name="c.png",
        price="50",
        discount=5,
        discount_type=shop["fixed"].pk,
        product_attribute=[{"attribute_id": shop["color"].pk, "attribute_value_id": shop["values"][1].pk}],
        total_quantity="",
    )
    assert client.post(f"/api/v1/product/update/{p.pk}", body, format="json").json()["status"] is True
    p.refresh_from_db()
    assert p.status is True and p.country_id == 2 and p.special_price == 45.0 and p.total_quantity == 10  # publishes
    assert ProductDescription.objects.get(product=p, language__language_code="en").product_name == "Phone Y"
    assert list(ProductGallery.objects.filter(product=p).values_list("image_name", flat=True)) == ["c.png"]
    assert list(ProductAttribute.objects.filter(product=p).values_list("attribute_value_id", flat=True)) == [
        shop["values"][1].pk
    ]
    assert client.post("/api/v1/product/update/99999", body, format="json").json() == {
        "status": False,
        "message": "Product not found.",
        "code": 200,
    }


def test_edit_returns_the_product_for_the_form(shop):
    client = api(make_user())
    client.post("/api/v1/product/create", form(shop, discount=10, discount_type=shop["percent"].pk), format="json")
    p = Product.objects.get()
    rec = client.get(f"/api/v1/product/edit?product_id={p.pk}").json()["records"][0]
    assert (
        rec["product_name"],
        rec["store_id"],
        rec["category_id"],
        rec["discount_type"],
        rec["product_code_type"],
    ) == ("Phone X", shop["store"].pk, shop["category"].pk, shop["percent"].pk, None)
    assert rec["keywords"] == ["phone", "smart"] and [g["image_name"] for g in rec["gallery"]] == ["a.png", "b.png"]
    assert (
        rec["attr"][0]["attribute_value"]["attribute_value_name"] == "Red"
        and rec["category"]["category_name"] == "Phones"
    )
    assert client.get("/api/v1/product/edit?product_id=999").json()["message"] == "Product not found."


def test_category_attributes_for_a_new_and_an_existing_product(shop, world):
    client = api(make_user())
    other = attribute(world, "Size")
    big = AttributeValue.objects.create(attribute=other, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=other, attribute_value=big, language=world["en"], attribute_value_name="Big"
    )
    new = client.post("/api/v1/category/attributes", {"category_id": shop["category"].pk}, format="json").json()
    assert [r["attribute_name"] for r in new["records"]] == ["Color"]
    assert [v["attribute_value_name"] for v in new["records"][0]["attribute_values"]] == ["Red", "Blue"]
    assert [r["attribute_name"] for r in new["dropdown"]] == ["Size"]  # the country's other attributes

    client.post("/api/v1/product/create", form(shop), format="json")
    p = Product.objects.get()
    own = client.post(
        "/api/v1/category/attributes", {"category_id": shop["category"].pk, "product_id": p.pk}, format="json"
    ).json()
    # every value it can take is offered, the product's own choice is marked
    assert [v["attribute_value_name"] for v in own["records"][0]["attribute_values"]] == ["Red", "Blue"]
    assert own["records"][0]["selected"] == [shop["values"][0].pk] and own["dropdown"] == []

    # an attribute connected to the category AFTER the product was made shows up on the product too
    CategoryAttribute.objects.create(category=shop["category"], attribute=other)
    later = client.post(
        "/api/v1/category/attributes", {"category_id": shop["category"].pk, "product_id": p.pk}, format="json"
    ).json()
    assert [r["attribute_name"] for r in later["records"]] == ["Color", "Size"]
    assert later["records"][1]["selected"] == []
    assert (
        client.post("/api/v1/category/attributes", {"category_id": 999}, format="json").json()["message"]
        == "Category not found"
    )
    assert (
        client.post("/api/v1/category/attributes", {}, format="json").json()["message"]
        == "The category id field is required."
    )


def test_two_attributes_with_one_name_are_both_offered(shop, world):
    """Two "Color" lists with different values are two attributes: the product form shows both, with their values."""
    second = attribute(world, "Color")
    for name in ("Dark Blue", "Light Green"):
        v = AttributeValue.objects.create(attribute=second, country=world["india"])
        AttributeValueDescription.objects.create(
            attribute=second, attribute_value=v, language=world["en"], attribute_value_name=name
        )
    CategoryAttribute.objects.create(category=shop["category"], attribute=second)
    client = api(make_user())
    records = client.post("/api/v1/category/attributes", {"category_id": shop["category"].pk}, format="json").json()[
        "records"
    ]
    assert [r["id"] for r in records] == [shop["color"].pk, second.pk]
    assert [v["attribute_value_name"] for v in records[1]["attribute_values"]] == ["Dark Blue", "Light Green"]


def test_unlink_an_attribute_from_product_and_category(shop):
    client = api(make_user())
    client.post("/api/v1/product/create", form(shop), format="json")
    p = Product.objects.get()
    body = {"attribute_id": shop["color"].pk, "product_id": p.pk, "category_id": shop["category"].pk}
    assert client.post("/api/v1/product/attribute/unlink", body, format="json").json()["status"] is True
    assert not ProductAttribute.objects.filter(product=p).exists()
    assert not CategoryAttribute.objects.filter(category=shop["category"]).exists()
    assert (
        client.post("/api/v1/product/attribute/unlink", {"attribute_id": 1}, format="json").json()["message"]
        == "product_id or category_id is required."
    )


def test_pickers(shop, world):
    client = api(make_user())
    assert [d["discount_type"] for d in client.get("/api/v1/discount/type/list").json()["records"]] == [
        "Percent",
        "Fix",
    ]
    picked = client.get("/api/v1/store/list", {"is_limit": 0, "named": 1}).json()["records"]
    assert [(s["id"], s["store_name"]) for s in picked] == [(shop["store"].pk, "Main store")]
    category(world, "Smartphones")
    found = client.get("/api/v1/get_category?type=search&keyword=phone").json()["records"]
    assert (
        sorted(r["category_name"] for r in found) == ["Phones", "Smartphones"]
        and found[0]["pathByName"][-1] == found[0]["category_name"]
    )
    assert client.get("/api/v1/get_category?type=search&keyword=").json()["records"] == []
    from rest_framework.test import APIClient

    assert APIClient().get("/api/v1/get_category?type=search&keyword=phone").status_code == 200  # public, like Laravel


def test_permissions_are_enforced(shop):
    viewer = make_user("staff", "v@example.com")
    viewer.role = Role.objects.create(
        name="v",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "VIEW", "is_checked": True}]}]
        ),
    ).pk
    viewer.save()
    client = api(viewer)
    assert client.post("/api/v1/product/create", form(shop), format="json").status_code == 403
    assert client.post("/api/v1/product/update/1", form(shop), format="json").status_code == 403
    assert api(make_user("user", "c@example.com")).get("/api/v1/store/list").status_code == 403


def test_each_picture_can_keep_its_own_folder(shop):
    images = [
        {"image_name": "a.png", "dir_name": "store_documents"},
        {"image_name": "b.png", "dir_name": "uploads"},
        "c.png",
    ]
    body = form(shop, image_name=images, featured_dir_name="fallback")
    assert api(make_user()).post("/api/v1/product/create", body, format="json").json()["status"] is True
    got = list(ProductGallery.objects.order_by("id").values_list("image_name", "dir_name"))
    assert got == [("a.png", "store_documents"), ("b.png", "uploads"), ("c.png", "fallback")]


def test_save_for_later_needs_only_a_name_and_a_store(shop):
    client = api(make_user())
    assert (
        client.post("/api/v1/product/save-in-draft", {"store_id": shop["store"].pk}, format="json").json()["message"]
        == "The product name field is required."
    )
    res = client.post(
        "/api/v1/product/save-in-draft", {"store_id": shop["store"].pk, "product_name": "Half done"}, format="json"
    ).json()
    assert res["status"] is True and res["product_id"]
    p = Product.objects.get()
    assert p.status is False and p.price is None and p.quantity is None
    assert ProductDescription.objects.filter(product=p).count() == 2 and not ProductGallery.objects.exists()


def test_a_draft_is_updated_in_place_and_keeps_what_was_not_sent(shop):
    client = api(make_user())
    first = client.post("/api/v1/product/save-in-draft", form(shop, product_name="Draft"), format="json").json()
    pid = first["product_id"]
    assert ProductGallery.objects.filter(product_id=pid).count() == 2
    again = client.post(
        "/api/v1/product/save-in-draft",
        {"product_id": pid, "store_id": shop["store"].pk, "product_name": "Draft 2", "price": "5"},
        format="json",
    ).json()
    assert again["product_id"] == pid and Product.objects.count() == 1
    p = Product.objects.get()
    assert p.price == Decimal("5") and p.status is False
    assert ProductGallery.objects.filter(product_id=pid).count() == 2  # pictures not sent: kept
    assert ProductDescription.objects.get(product=p, language__language_code="en").product_name == "Draft 2"
    assert (
        client.post(
            "/api/v1/product/save-in-draft",
            {"product_id": 9999, "store_id": shop["store"].pk, "product_name": "x"},
            format="json",
        ).json()["message"]
        == "Product not found."
    )


def test_submitting_the_full_form_publishes_a_draft(shop):
    client = api(make_user())
    pid = client.post(
        "/api/v1/product/save-in-draft", {"store_id": shop["store"].pk, "product_name": "Draft"}, format="json"
    ).json()["product_id"]
    assert client.post(f"/api/v1/product/update/{pid}", form(shop), format="json").json()["status"] is True
    assert Product.objects.get(pk=pid).status is True
    assert [r["status"] for r in client.get("/api/v1/product/list").json()["data"]] == [1]


def test_a_draft_can_only_be_saved_into_a_store_the_user_may_use(shop, world):
    other = Store.objects.create(created_by=1, country=world["india"])
    staff = make_user("staff", "dr@example.com")
    StoreStaff.objects.create(store=shop["store"], user=staff)
    staff.role = Role.objects.create(
        name="draft",
        permission=json.dumps(
            [{"name": "Product", "is_checked": True, "permission": [{"name": "ADD", "is_checked": True}]}]
        ),
    ).pk
    staff.save()
    res = (
        api(staff)
        .post("/api/v1/product/save-in-draft", {"store_id": other.pk, "product_name": "x"}, format="json")
        .json()
    )
    assert res["message"] == "You cannot add products to this store."


def test_stores_without_a_name_are_not_offered(shop, world):
    Store.objects.create(created_by=1, country=world["india"])  # started and never finished: no address row
    blank = Store.objects.create(created_by=1, country=world["india"])
    StoreAddress.objects.create(store=blank, language=world["en"], store_name="  ")
    names = [
        s["store_name"]
        for s in api(make_user()).get("/api/v1/store/list", {"is_limit": 0, "named": 1}).json()["records"]
    ]
    assert names == ["Main store"]


def test_description_and_specification_are_cleaned_of_scripts_and_an_empty_editor_is_refused(shop):
    client = api(make_user())
    dirty = '<h2>Specs</h2><p onclick="x()">Fast <strong>chip</strong></p><script>alert(1)</script><iframe src="https://e"></iframe>'
    made = client.post(
        "/api/v1/product/create",
        form(shop, product_description=dirty, product_specification='<ul><li>5G</li></ul><img src="x" onerror="y()">'),
        format="json",
    ).json()
    assert made["status"] is True
    stored = ProductDescription.objects.filter(product=Product.objects.get(), language__language_code="en").get()
    assert stored.description == "<h2>Specs</h2><p>Fast <strong>chip</strong></p>"
    assert "onerror" not in stored.specification and "<li>5G</li>" in stored.specification
    # an editor that was cleared leaves `<p></p>`: that is not a description
    empty = client.post(
        "/api/v1/product/create", form(shop, product_sku="SKU-2", product_description="<p></p>"), format="json"
    )
    assert empty.json()["message"] == "The product description field is required."
    too_long = "<p>" + "x" * 50_000 + "</p>"
    assert (
        client.post(
            "/api/v1/product/create", form(shop, product_sku="SKU-3", product_specification=too_long), format="json"
        ).json()["message"]
        == "The product specification is too long."
    )
    # an empty specification is fine, and stored as nothing
    ok = client.post(
        "/api/v1/product/create", form(shop, product_sku="SKU-4", product_specification="<p></p>"), format="json"
    ).json()
    assert ok["status"] is True
    assert ProductDescription.objects.filter(
        product__product_sku="SKU-4", language__language_code="en"
    ).get().specification in ("", None)
