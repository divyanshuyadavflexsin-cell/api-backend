import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.catalog.models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Category,
    CategoryAttribute,
    Product,
    ProductAttribute,
)
from apps.vendors.models import Store

pytestmark = pytest.mark.django_db


def make_user(user_type="admin", email="a@example.com"):
    return User.objects.create(email=email, user_type=user_type, status=1, first_name="A", last_name="B", country_id=1)


def api(user=None):
    client = APIClient()
    if user:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return client


def attribute(world, name_en, name_es=None, country="india", **kw):
    a = Attribute.objects.create(type="dropdown", country=world.get(country), **kw)
    AttributeDescription.objects.create(attribute=a, language=world["en"], attribute_name=name_en)
    AttributeDescription.objects.create(attribute=a, language=world["es"], attribute_name=name_es or name_en)
    return a


def value(world, attr, name, **kw):
    v = AttributeValue.objects.create(attribute=attr, country=kw.pop("country", world["india"]), **kw)
    AttributeValueDescription.objects.create(
        attribute=attr, attribute_value=v, language=world["en"], attribute_value_name=name
    )
    return v


LIST = "/api/v1/product/attribute/list"


def test_list_has_the_laravel_shape_with_values(world):
    size = attribute(world, "Size")
    value(world, size, "Small")
    value(world, size, "Large")
    body = api(make_user()).get(LIST).json()
    assert body["status"] is True and body["code"] == 200
    assert body["paginate"] == [{"total_records": 1, "current_page_records": 1}]
    record = body["records"][0]
    assert (record["attribute_id"], record["attribute_name"], record["type"]) == (size.pk, "Size", "dropdown")
    assert [v["attribute_value_name"] for v in record["attribute_values"]] == ["Small", "Large"]
    assert record["created_at"] is None or len(record["created_at"]) == 19  # 'Y-m-d H:i:s'
    assert {"product_id", "product_name", "product_sku", "product"} <= set(record)


def test_search_matches_part_of_the_name_without_regard_to_case(world):
    attribute(world, "Color")
    attribute(world, "Size")
    names = [r["attribute_name"] for r in api(make_user()).get(LIST, {"keyword": "COL"}).json()["records"]]
    assert names == ["Color"]


def test_language_selects_the_name(world):
    attribute(world, "Color", "Color (es)")
    es = api(make_user()).get(LIST, {"language_code": "es"}).json()["records"][0]
    assert es["attribute_name"] == "Color (es)"


def test_sorting_by_name_works_and_unknown_columns_do_not_crash(world):
    for name in ("Banana", "Apple", "Cherry"):
        attribute(world, name)
    client = api(make_user())
    asc = [
        r["attribute_name"] for r in client.get(LIST, {"orderby": "attribute_name", "orderto": "asc"}).json()["records"]
    ]
    desc = [
        r["attribute_name"]
        for r in client.get(LIST, {"orderby": "attribute_name", "orderto": "desc"}).json()["records"]
    ]
    assert asc == ["Apple", "Banana", "Cherry"] and desc == ["Cherry", "Banana", "Apple"]
    assert (
        client.get(LIST, {"orderby": "no_such_column; drop table users"}).json()["status"] is True
    )  # falls back to id


def test_paging_and_is_limit(world):
    for i in range(25):
        attribute(world, f"Attr {i:02d}")
    client = api(make_user())
    page2 = client.get(LIST, {"page": 2, "per_page": 10, "orderby": "attribute_name", "orderto": "asc"}).json()
    assert page2["paginate"] == [{"total_records": 25, "current_page_records": 10}]
    assert page2["records"][0]["attribute_name"] == "Attr 10"
    last = client.get(LIST, {"page": 3, "per_page": 10}).json()
    assert last["paginate"][0]["current_page_records"] == 5
    everything = client.get(LIST, {"is_limit": 0}).json()
    assert len(everything["records"]) == 25


def test_country_rule_shows_global_and_local_attributes_but_not_other_countries(world):
    attribute(world, "India only", country="india")
    attribute(world, "Panama only", country="panama")
    Attribute.objects.filter(pk=attribute(world, "Global").pk).update(country=None)
    client = api(make_user())
    names = lambda r: sorted(x["attribute_name"] for x in r.json()["records"])  # noqa: E731
    assert names(client.get(LIST, HTTP_COUNTRY_ID="1")) == ["Global", "India only"]
    assert names(client.get(LIST, HTTP_COUNTRY_ID="2")) == ["Global", "Panama only"]


def test_an_attribute_in_another_country_appears_if_a_product_there_uses_it(world):
    store = Store.objects.create(created_by=1)
    used = attribute(world, "Used in Panama", country="india")
    product = Product.objects.create(
        store=store, country=world["panama"], sub_category_id=0, product_variant=0, created_by=1
    )
    value_row = value(world, used, "X", country=world["india"])
    ProductAttribute.objects.create(product=product, attribute=used, attribute_value=value_row)
    names = [r["attribute_name"] for r in api(make_user()).get(LIST, HTTP_COUNTRY_ID="2").json()["records"]]
    assert "Used in Panama" in names


def test_deleted_attributes_are_hidden(world):
    a = attribute(world, "Gone")
    Attribute.objects.filter(pk=a.pk).update(is_deleted=True)
    assert api(make_user()).get(LIST).json()["records"] == []


def test_the_list_does_not_run_a_query_per_row(world, django_assert_max_num_queries):
    for i in range(30):
        a = attribute(world, f"A{i}")
        value(world, a, "v")
    client = api(make_user())
    with django_assert_max_num_queries(14):  # Laravel ran 3 to 4 queries for every attribute
        assert len(client.get(LIST, {"per_page": 30}).json()["records"]) == 30


def test_create_stores_the_name_in_both_languages(world):
    res = api(make_user()).post(
        "/api/v1/product/attribute/create", {"type": "dropdown", "attribute_name": "Weight"}, format="json"
    )
    assert res.json() == {
        "status": True,
        "message": "Product attribute has been created successfully.",
        "code": 200,
    }
    a = Attribute.objects.get()
    assert a.country_id == 1 and a.created_by is not None
    assert sorted(
        AttributeDescription.objects.filter(attribute=a).values_list("language__language_code", "attribute_name")
    ) == [
        ("en", "Weight"),
        ("es", "Weight"),
    ]


def test_create_uses_the_country_header_and_validates_like_laravel(world):
    client = api(make_user())
    client.post(
        "/api/v1/product/attribute/create",
        {"type": "text", "attribute_name": "X"},
        format="json",
        HTTP_COUNTRY_ID="2",
    )
    assert Attribute.objects.get().country_id == 2
    assert (
        client.post("/api/v1/product/attribute/create", {"attribute_name": "X"}, format="json").json()["message"]
        == "The type field is required."
    )
    assert (
        client.post("/api/v1/product/attribute/create", {"type": "t"}, format="json").json()["message"]
        == "The attribute name field is required."
    )


def test_a_failing_translator_keeps_the_original_name(world):
    from apps.catalog import attribute_services as services

    class Broken:
        def translate(self, text, source, target):
            raise RuntimeError("service down")

    services.create_attribute(user=make_user(), type="t", name="Plain", country_id=1, translator=Broken())
    assert set(AttributeDescription.objects.values_list("attribute_name", flat=True)) == {"Plain"}


def test_update_changes_both_names_and_an_unknown_id_is_a_clean_error(world):
    a = attribute(world, "Old")
    client = api(make_user())
    ok = client.post(
        f"/api/v1/product/attribute/update/{a.pk}", {"type": "text", "attribute_name": "New"}, format="json"
    ).json()
    assert ok["message"] == "Product attribute has been updated successfully."
    assert set(AttributeDescription.objects.filter(attribute=a).values_list("attribute_name", flat=True)) == {"New"}
    missing = client.post(
        "/api/v1/product/attribute/update/9999", {"type": "text", "attribute_name": "N"}, format="json"
    ).json()
    assert missing == {"status": False, "message": "Product attribute not found.", "code": 200}


def test_delete_hides_the_attribute_and_removes_it_from_products_and_categories(world):
    store = Store.objects.create(created_by=1)
    a, other = attribute(world, "Doomed"), attribute(world, "Kept")
    v = value(world, a, "v")
    product = Product.objects.create(
        store=store, country=world["india"], sub_category_id=0, product_variant=0, created_by=1
    )
    ProductAttribute.objects.create(product=product, attribute=a, attribute_value=v)
    category = Category.objects.create(country=world["india"])
    CategoryAttribute.objects.bulk_create(
        [
            CategoryAttribute(category=category, attribute=a),
            CategoryAttribute(category=category, attribute=other),
        ]
    )

    res = api(make_user()).delete(f"/api/v1/product/attribute/delete/{a.pk}").json()
    assert res["message"] == "Product attribute has been deleted successfully."
    assert Attribute.objects.get(pk=a.pk).is_deleted and AttributeValue.objects.get(pk=v.pk).is_deleted
    assert not ProductAttribute.objects.filter(attribute=a).exists()
    assert list(CategoryAttribute.objects.values_list("attribute_id", flat=True)) == [other.pk]


def test_unauthenticated_and_customer_callers_are_refused(world):
    assert api().get(LIST).status_code == 401
    customer = api(make_user(user_type="user", email="shopper@example.com"))
    assert customer.get(LIST).status_code == 403
    assert customer.delete("/api/v1/product/attribute/delete/1").status_code == 403  # Laravel allowed this
