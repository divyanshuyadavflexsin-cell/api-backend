import base64
import json
from io import BytesIO

import pytest
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.tokens import issue_token
from apps.catalog.models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductDescription,
)
from apps.vendors.models import Store

pytestmark = pytest.mark.django_db
LIST, CREATE = "/api/v1/product/attribute/value/list", "/api/v1/product/attribute/value/create"


def user(user_type="admin", role=None, email="a@example.com"):
    return User.objects.create(email=email, user_type=user_type, status=1, role=role, country_id=1)


def api(who):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    return client


def attribute(world, name="Size", country="india"):
    a = Attribute.objects.create(type="Check Box", country=world[country])
    for code in ("en", "es"):
        AttributeDescription.objects.create(
            attribute=a, language=world[code], attribute_name=f"{name}" if code == "en" else f"{name} es"
        )
    return a


def value(world, attr, name, country="india", **kw):
    v = AttributeValue.objects.create(attribute=attr, country=world[country], **kw)
    for code in ("en", "es"):
        AttributeValueDescription.objects.create(
            attribute=attr,
            attribute_value=v,
            language=world[code],
            attribute_value_name=name if code == "en" else f"{name} es",
        )
    return v


def product(world, name="Boot", country="india", **kw):
    p = Product.objects.create(
        store=Store.objects.create(created_by=1),
        country=world[country],
        sub_category_id=0,
        product_variant=0,
        created_by=1,
        **kw,
    )
    ProductDescription.objects.create(product=p, language=world["en"], product_name=name)
    return p


def png(size=(3, 3)) -> str:
    buffer = BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def role_for(**modules) -> int:
    permission = [
        {"name": n, "is_checked": True, "permission": [{"name": a, "is_checked": True} for a in acts]}
        for n, acts in modules.items()
    ]
    return Role.objects.create(name="r", guard_name="web", permission=json.dumps(permission)).pk


# ------------------------------------------------------------------------------- list
def test_list_has_the_laravel_shape(world):
    size = attribute(world)
    p = product(world, "XT-6", brand="Salomon", gtin="123", product_sku="SKU1")
    value(world, size, "Small", product=p)
    body = api(user()).get(LIST, {"attribute_id": size.pk}).json()
    assert body["paginate"] == [{"total_records": 1, "current_page_records": 1}]
    r = body["records"][0]
    assert (r["attribute_value_name"], r["attribute_name"], r["product_name"], r["gtin"]) == (
        "Small",
        "Size",
        "XT-6",
        "123",
    )
    assert r["products"] == [
        {"product_id": p.pk, "product_name": "XT-6", "brand": "Salomon", "gtin": "123", "mpn": "", "sku": "SKU1"}
    ]
    assert {"attribute_value_id", "image_url", "image_mime", "created_at"} <= set(r)


def test_only_the_requested_attributes_values_are_listed(world):
    a, b = attribute(world, "Size"), attribute(world, "Color")
    value(world, a, "S")
    value(world, b, "Red")
    names = [r["attribute_value_name"] for r in api(user()).get(LIST, {"attribute_id": a.pk}).json()["records"]]
    assert names == ["S"]


def test_search_matches_the_value_or_the_attribute_name(world):
    a, b = attribute(world, "Size"), attribute(world, "Color")
    value(world, a, "Large")
    value(world, b, "Red")
    client = api(user())
    assert [r["attribute_value_name"] for r in client.get(LIST, {"keyword": "larg"}).json()["records"]] == ["Large"]
    assert [r["attribute_value_name"] for r in client.get(LIST, {"keyword": "color"}).json()["records"]] == ["Red"]


def test_sorting_by_value_attribute_product_and_brand_and_unknown_columns(world):
    size, color = attribute(world, "Size"), attribute(world, "Color")
    value(world, size, "B", product=product(world, "Zeta", brand="Acme"))
    value(world, color, "A", product=product(world, "Alpha", brand="Zed"))
    client = api(user())
    names = lambda **q: [r["attribute_value_name"] for r in client.get(LIST, {"orderto": "asc", **q}).json()["records"]]  # noqa: E731
    assert names(orderby="attribute_value_name") == ["A", "B"]
    assert names(orderby="attribute_name") == ["A", "B"]  # Color before Size
    assert names(orderby="product_name") == ["A", "B"]  # Alpha before Zeta
    assert names(orderby="brand") == ["B", "A"]  # Acme before Zed
    assert client.get(LIST, {"orderby": "id; DROP TABLE users"}).json()["status"] is True


def test_paging(world):
    a = attribute(world)
    for i in range(12):
        value(world, a, f"V{i:02d}")
    page2 = (
        api(user()).get(LIST, {"page": 2, "per_page": 5, "orderby": "attribute_value_name", "orderto": "asc"}).json()
    )
    assert page2["paginate"] == [{"total_records": 12, "current_page_records": 5}]
    assert page2["records"][0]["attribute_value_name"] == "V05"


def test_country_rule_and_language(world):
    a = attribute(world)
    value(world, a, "India value", country="india")
    value(world, a, "Panama value", country="panama")
    client = api(user())
    assert [r["attribute_value_name"] for r in client.get(LIST, HTTP_COUNTRY_ID="2").json()["records"]] == [
        "Panama value"
    ]
    assert [r["attribute_value_name"] for r in client.get(LIST, {"language_code": "es"}).json()["records"]] == [
        "India value es"
    ]


def test_a_value_with_two_descriptions_in_one_language_is_listed_once(world):
    a = attribute(world)
    v = value(world, a, "Twice")
    AttributeValueDescription.objects.create(
        attribute=a, attribute_value=v, language=world["en"], attribute_value_name="Twice (dup)"
    )
    assert len(api(user()).get(LIST).json()["records"]) == 1  # Laravel listed it twice


def test_the_picture_kept_in_the_row_comes_back_as_a_data_url(world):
    a = attribute(world)
    value(world, a, "Pic", image_name="x.png", image_data=png(), image_mime="image/png")
    url = api(user()).get(LIST).json()["records"][0]["image_url"]
    assert url.startswith("data:image/png;base64,")


def test_a_deleted_product_is_not_shown_on_the_value(world):
    a = attribute(world)
    p = product(world, "Gone")
    value(world, a, "V", product=p)
    Product.objects.filter(pk=p.pk).update(is_deleted=True)
    r = api(user()).get(LIST).json()["records"][0]
    assert r["products"] == [] and r["product_name"] == "" and r["product_id"] == p.pk


def test_the_list_does_not_run_a_query_per_row(world, django_assert_max_num_queries):
    a = attribute(world)
    for i in range(30):
        value(world, a, f"V{i}", product=product(world, f"P{i}"))
    client = api(user())
    with django_assert_max_num_queries(8):
        assert len(client.get(LIST, {"per_page": 30}).json()["records"]) == 30


# ----------------------------------------------------------------------------- create
def post(client, url, data, **kw):
    return client.post(url, data, format="json", **kw)


def test_create_stores_the_name_in_both_languages_and_a_picture(world):
    a = attribute(world)
    p = product(world)
    res = post(
        api(user()),
        CREATE,
        {"attribute_id": a.pk, "attribute_value_name": "Blue", "product_id": p.pk, "image_base64": png()},
    ).json()
    assert res["message"] == "Attribute value has been created successfully." and res["product_id"] == p.pk
    v = AttributeValue.objects.get(pk=res["attribute_value_id"])
    assert v.image_mime == "image/png" and v.image_data and v.image_name.endswith(".png") and v.country_id == 1
    assert sorted(
        AttributeValueDescription.objects.filter(attribute_value=v).values_list(
            "language__language_code", "attribute_value_name"
        )
    ) == [("en", "Blue"), ("es", "Blue")]


def test_create_validates_like_laravel(world):
    a = attribute(world)
    client = api(user())
    assert (
        post(client, CREATE, {"attribute_value_name": "x"}).json()["message"] == "The attribute id field is required."
    )
    assert (
        post(client, CREATE, {"attribute_id": a.pk}).json()["message"] == "The attribute value name field is required."
    )
    assert (
        post(client, CREATE, {"attribute_id": 999, "attribute_value_name": "x"}).json()["message"]
        == "The selected attribute id is invalid."
    )
    assert (
        post(client, CREATE, {"attribute_id": a.pk, "attribute_value_name": "x", "product_id": 999}).json()["message"]
        == "The selected product id is invalid."
    )
    assert (
        post(client, CREATE, {"attribute_id": a.pk, "attribute_value_name": "x", "product_id": "abc"}).json()["message"]
        == "The product id must be an integer."
    )
    assert AttributeValue.objects.count() == 0


@pytest.mark.parametrize(
    ("image", "message"),
    [
        ("", None),
        ("!!!not base64!!!", "Invalid or empty image string."),
        (base64.b64encode(b"just text").decode(), "Image string is not a valid image."),
    ],
)
def test_bad_pictures_are_refused_with_laravels_messages(world, image, message):
    a = attribute(world)
    res = post(api(user()), CREATE, {"attribute_id": a.pk, "attribute_value_name": "x", "image_base64": image}).json()
    assert (res["status"], res.get("message")) == (
        (True, "Attribute value has been created successfully.") if message is None else (False, message)
    )


def test_a_picture_over_10mb_is_refused(world):
    a = attribute(world)
    big = base64.b64encode(b"\x89PNG" + b"0" * (10 * 1024 * 1024 + 10)).decode()
    res = post(api(user()), CREATE, {"attribute_id": a.pk, "attribute_value_name": "x", "image_base64": big}).json()
    assert res["message"] == "Image must not exceed 10MB."


def test_a_link_is_kept_as_a_link(world):
    a = attribute(world)
    post(
        api(user()),
        CREATE,
        {"attribute_id": a.pk, "attribute_value_name": "x", "image": "https://cdn.example.com/a.png"},
    )
    assert AttributeValue.objects.get().image_name == "https://cdn.example.com/a.png"


# ----------------------------------------------------------------------------- update
def test_update_changes_the_names_and_keeps_country_and_picture(world):
    a = attribute(world)
    v = value(world, a, "Old", country="panama", image_name="keep.png", image_data=png(), image_mime="image/png")
    res = post(
        api(user()),
        f"/api/v1/product/attribute/value/update/{v.pk}",
        {"attribute_id": a.pk, "attribute_value_name": "New"},
        HTTP_COUNTRY_ID="1",
    ).json()
    assert res["message"] == "Attribute value has been updated successfully."
    v.refresh_from_db()
    assert (
        v.country_id == 2 and v.image_name == "keep.png" and v.image_data
    )  # Laravel changed the country and wiped the picture
    assert set(
        AttributeValueDescription.objects.filter(attribute_value=v).values_list("attribute_value_name", flat=True)
    ) == {"New"}


def test_update_can_replace_the_picture_and_set_or_clear_the_product(world):
    a = attribute(world)
    p = product(world)
    v = value(world, a, "V")
    client = api(user())
    post(
        client,
        f"/api/v1/product/attribute/value/update/{v.pk}",
        {"attribute_id": a.pk, "attribute_value_name": "V", "product_id": p.pk, "image_base64": png((5, 5))},
    )
    v.refresh_from_db()
    assert v.product_id == p.pk and v.image_mime == "image/png"
    post(
        client,
        f"/api/v1/product/attribute/value/update/{v.pk}",
        {"attribute_id": a.pk, "attribute_value_name": "V", "product_id": ""},
    )
    v.refresh_from_db()
    assert v.product_id is None


def test_update_of_an_unknown_value_is_a_clean_error(world):
    a = attribute(world)
    res = post(
        api(user()), "/api/v1/product/attribute/value/update/999", {"attribute_id": a.pk, "attribute_value_name": "x"}
    ).json()
    assert res == {"status": False, "message": "Attribute value not found.", "code": 200}


# ----------------------------------------------------------------------------- delete
def test_delete_hides_the_value(world):
    a = attribute(world)
    v = value(world, a, "V")
    client = api(user())
    assert (
        client.delete(f"/api/v1/product/attribute/value/delete/{v.pk}").json()["message"]
        == "Attribute Value has been deleted sucessfully."
    )
    assert client.get(LIST).json()["records"] == [] and AttributeValue.objects.get(pk=v.pk).is_deleted
    assert client.delete("/api/v1/product/attribute/value/delete/999").json()["message"] == "Attribute value not found."


# --------------------------------------------------------------------- product picker
def test_product_basic_list_is_country_scoped_with_an_english_fallback_and_search(world):
    p1 = product(world, "Red Boot", gtin="999")
    p2 = product(world, "Blue Shoe")
    product(world, "Panama Boot", country="panama")
    ProductDescription.objects.create(product=p2, language=world["es"], product_name="Zapato Azul")
    client = api(user())
    base = client.get("/api/v1/product/basic/list").json()["records"]
    assert [r["product_name"] for r in base] == ["Blue Shoe", "Red Boot"] and {
        "product_id",
        "gtin",
        "product_name",
    } == set(base[0])
    assert (
        client.get("/api/v1/product/basic/list", {"language_code": "es"}).json()["records"][0]["product_name"]
        == "Zapato Azul"
    )
    assert [
        r["product_name"] for r in client.get("/api/v1/product/basic/list", {"keyword": "999"}).json()["records"]
    ] == ["Red Boot"]
    assert [
        r["product_id"] for r in client.get("/api/v1/product/basic/list", {"keyword": str(p2.pk)}).json()["records"]
    ] == [p2.pk]
    assert [
        r["product_name"] for r in client.get("/api/v1/product/basic/list", HTTP_COUNTRY_ID="2").json()["records"]
    ] == ["Panama Boot"]
    assert p1.pk  # created


# -------------------------------------------------------------------------- permissions
def test_each_value_endpoint_needs_its_own_action(world):
    a = attribute(world)
    viewer = api(user("staff", role_for(**{"Product Attribute": ["VIEW"]}), "v@example.com"))
    assert viewer.get(LIST).status_code == 200
    assert viewer.get("/api/v1/product/basic/list").status_code == 200  # the picker belongs to the same screen
    assert post(viewer, CREATE, {"attribute_id": a.pk, "attribute_value_name": "x"}).status_code == 403
    assert viewer.delete("/api/v1/product/attribute/value/delete/1").status_code == 403
    nobody = api(user("staff", role_for(Store=["VIEW"]), "n@example.com"))
    assert nobody.get(LIST).status_code == 403
    assert api(user("user", None, "c@example.com")).get(LIST).status_code == 403
    assert APIClient().get(LIST).status_code == 401


def test_a_request_over_the_size_limit_gets_a_clean_413_not_a_server_error(world):
    a = attribute(world)
    huge = base64.b64encode(b"0" * (20 * 1024 * 1024)).decode()
    res = api(user()).post(
        CREATE, {"attribute_id": a.pk, "attribute_value_name": "x", "image_base64": huge}, format="json"
    )
    assert res.status_code == 413 and res.json() == {
        "status": False,
        "message": "The request is too large.",
        "code": 413,
    }
