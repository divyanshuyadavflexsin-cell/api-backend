import pytest

from apps.catalog.models import Category, CategoryAttribute, CategoryDescription, ProductCategoryMapping
from apps.common.php_serialize import read_string_list

from .test_attributes import api, attribute, make_user

pytestmark = pytest.mark.django_db

FORM = {
    "category_name": "Phones",
    "description": "All phones",
    "image_name": "phones.png",
    "dir_name": "category",
    "attribute_id": [],
    "status": True,
    "features": ["Fast", "Cheap"],
    "meta_keywords": ["a", "b"],
}


def category(world, name, parent=None, country="india", **kw):  # noqa: F811
    c = Category.objects.create(parent=parent, country=world[country], **kw)
    for code in ("en", "es"):
        CategoryDescription.objects.create(
            category=c, language=world[code], category_name=f"{name}-{code}" if code == "es" else name, description="d"
        )
    return c


def test_php_serialized_features_are_read():
    assert read_string_list('a:2:{i:0;s:3:"abc";i:1;s:6:"héllo";}') == ["abc", "héllo"]
    assert read_string_list('["x"]') == ["x"] and read_string_list("") == [] and read_string_list("junk") == []


def test_list_has_parent_names_attributes_and_a_path(world):
    root = category(world, "Root")
    child = category(world, "Child", parent=root)
    grandchild = category(world, "Grand", parent=child)
    CategoryAttribute.objects.create(category=grandchild, attribute=attribute(world, "Color"))
    admin = make_user()

    rows = api(admin).get("/api/v1/category/list").json()
    assert [r["category_name"] for r in rows["records"]] == ["Grand", "Child", "Root"]
    assert rows["paginate"][0]["total_records"] == 3
    grand = rows["records"][0]
    assert grand["parent_name"] == "Child" and len(grand["attribute_id"]) == 1

    one = api(admin).get(f"/api/v1/category/list?category_id={grandchild.pk}").json()["records"][0]
    assert [p["category_name"] for p in one["parent"]] == ["Child", "Root"]
    assert [p["category_name"] for p in one["pathByName"]] == ["Root", "Child", "Grand"]


def test_list_filters_sort_and_country(world):
    category(world, "Banana")
    category(world, "Apple", status=False)
    category(world, "Other country", country="panama")
    admin = make_user()
    names = lambda q: [r["category_name"] for r in api(admin).get(f"/api/v1/category/list?{q}").json()["records"]]  # noqa: E731
    assert names("orderby=category_name&orderto=asc") == ["Apple", "Banana"]
    assert names("alphabetic_search=B") == ["Banana"]
    assert names("keyword=ppl") == ["Apple"]
    assert names("status=0") == ["Apple"]
    assert names("orderby=name;drop") == ["Apple", "Banana"]  # unknown column: newest first
    assert (
        api(admin).get("/api/v1/category/list", HTTP_COUNTRY_ID="2").json()["records"][0]["category_name"]
        == "Other country"
    )
    assert api(admin).get("/api/v1/category/list?per_page=1&page=2").json()["paginate"][0]["total_records"] == 2


def test_parent_dropdowns(world):
    root = category(world, "Root")
    category(world, "Kid", parent=root)
    admin = make_user()
    assert [r["category_name"] for r in api(admin).get("/api/v1/category/list/parent").json()["records"]] == ["Root"]
    assert [
        r["category_name"] for r in api(admin).get(f"/api/v1/category/list/parent/{root.pk}").json()["records"]
    ] == ["Kid"]


def test_create_edit_and_validation(world):
    admin, client = make_user(), api(make_user(email="b@example.com"))
    color = attribute(world, "Color")
    client = api(admin)
    bad = client.post("/api/v1/category/create", {**FORM, "category_name": ""}, format="json").json()
    assert bad == {"status": False, "message": "The category name field is required.", "code": 200}
    assert (
        client.post("/api/v1/category/create", {**FORM}, format="json").json()["message"]
        == "The attribute id field is required."
    )

    res = client.post("/api/v1/category/create", {**FORM, "attribute_id": [color.pk]}, format="json").json()
    assert res["status"] is True
    created = Category.objects.get()
    assert created.country_id == 1 and created.created_by == admin.pk
    assert CategoryDescription.objects.filter(category=created).count() == 2
    assert list(CategoryAttribute.objects.values_list("attribute_id", flat=True)) == [color.pk]

    edit = {**FORM, "attribute_id": [], "category_name": "Mobiles"}
    assert (
        client.post(f"/api/v1/category/update/{created.pk}", edit, format="json").json()["message"]
        == "The attribute id field is required."
    )
    edit["attribute_id"] = [color.pk]
    assert (
        client.post(f"/api/v1/category/update/{created.pk}", {**edit, "status": 0}, format="json").json()["status"]
        is True
    )
    created.refresh_from_db()
    assert created.status is False and created.country_id == 1
    assert CategoryDescription.objects.get(category=created, language__language_code="en").category_name == "Mobiles"


def test_parent_rules(world):
    admin = make_user()
    client = api(admin)
    a = category(world, "A")
    b = category(world, "B", parent=a)
    form = {**FORM, "attribute_id": [attribute(world, "X").pk]}
    same = client.post(f"/api/v1/category/update/{a.pk}", {**form, "parent_id": a.pk}, format="json").json()
    assert same["status"] is False and "same category" in same["message"]
    loop = client.post(f"/api/v1/category/update/{a.pk}", {**form, "parent_id": b.pk}, format="json").json()
    assert loop["status"] is False and "own sub-categories" in loop["message"]
    other = category(world, "Pan", country="panama")
    assert (
        client.post("/api/v1/category/create", {**form, "parent_id": other.pk}, format="json").json()["status"] is False
    )


def test_delete_rules_and_status(world):
    from apps.catalog.models import Product
    from apps.vendors.models import Store

    admin = make_user()
    client = api(admin)
    root = category(world, "Root")
    kid = category(world, "Kid", parent=root)
    assert "sub-category" in client.delete(f"/api/v1/category/delete/{root.pk}").json()["message"]
    product = Product.objects.create(store=Store.objects.create(created_by=1), country=world["india"], created_by=1)
    ProductCategoryMapping.objects.create(product=product, category=kid)
    assert "products" in client.delete(f"/api/v1/category/delete/{kid.pk}").json()["message"]
    ProductCategoryMapping.objects.all().delete()
    assert client.delete(f"/api/v1/category/delete/{kid.pk}").json()["status"] is True
    assert client.delete(f"/api/v1/category/delete/{root.pk}").json()["status"] is True
    assert client.delete(f"/api/v1/category/delete/{root.pk}").json()["message"] == "Category not found."
    other = category(world, "Z")
    assert (
        client.post("/api/v1/category/status/change", {"id": other.pk, "status": 0}, format="json").json()["status"]
        is True
    )
    other.refresh_from_db()
    assert other.status is False


def test_permissions_are_enforced(world):
    import json

    from apps.accounts.models import Role

    def role_with(*actions):
        perm = [
            {"name": "Category", "is_checked": True, "permission": [{"name": a, "is_checked": True} for a in actions]}
        ]
        return Role.objects.create(name=f"r{len(actions)}", permission=json.dumps(perm))

    viewer = make_user("staff", "v@example.com")
    viewer.role = role_with("VIEW").pk
    viewer.save()
    client = api(viewer)
    assert client.get("/api/v1/category/list").json()["status"] is True
    assert client.post("/api/v1/category/create", {**FORM, "attribute_id": [1]}, format="json").status_code == 403
    assert client.delete("/api/v1/category/delete/1").status_code == 403
    assert api(make_user("user", "c@example.com")).get("/api/v1/category/list").status_code == 403


def test_deleted_attributes_are_not_listed_on_a_category(world):
    c = category(world, "Root")
    live, gone = attribute(world, "Live"), attribute(world, "Gone", is_deleted=True)
    CategoryAttribute.objects.bulk_create(
        [CategoryAttribute(category=c, attribute=live), CategoryAttribute(category=c, attribute=gone)]
    )
    record = api(make_user()).get("/api/v1/category/list").json()["records"][0]
    assert record["attribute_id"] == [live.pk]


def test_category_tree_is_nested_and_shows_inactive(world):
    root = category(world, "Root")
    kid = category(world, "Kid", parent=root, status=False)
    category(world, "Grand", parent=kid)
    category(world, "Other country", country="panama")
    category(world, "Deleted", parent=root, is_deleted=True)
    tree = api(make_user()).get("/api/v1/category/tree").json()["records"]
    assert [n["category_name"] for n in tree] == ["Root"]
    assert [(n["category_name"], n["status"]) for n in tree[0]["children"]] == [("Kid", 0)]
    assert tree[0]["children"][0]["children"][0]["category_name"] == "Grand"
    assert api(make_user("user", "t@example.com")).get("/api/v1/category/tree").status_code == 403


def test_category_description_is_cleaned_and_an_empty_editor_is_refused(world):
    client = api(make_user())
    color = attribute(world, "Color")
    base = {**FORM, "attribute_id": [color.pk]}
    empty = client.post("/api/v1/category/create", {**base, "description": "<p></p>"}, format="json").json()
    assert empty["message"] == "The description field is required."
    dirty = '<p>All <em>phones</em></p><script>alert(1)</script><a href="javascript:x()">bad</a>'
    assert (
        client.post("/api/v1/category/create", {**base, "description": dirty}, format="json").json()["status"] is True
    )
    description = (
        CategoryDescription.objects.filter(category=Category.objects.get(), language__language_code="en")
        .get()
        .description
    )
    assert description == '<p>All <em>phones</em></p><a rel="noopener noreferrer">bad</a>'
