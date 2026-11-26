import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.locations.models import Country, Language
from apps.vendors.models import UserBusinessDetail

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def countries(db):
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)


def make(user_type, email, first="A", country=1, role=None):
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name=first, last_name="Z", country_id=country, role=role
    )


def api(who, country=None):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}")
    if country:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID=str(country))
    return client


def owned_role(name="Viewer", owner="1", **modules):
    permission = [
        {
            "name": n,
            "is_checked": bool(modules.get(n)),
            "permission": [{"name": a, "is_checked": a in modules.get(n, [])} for a in acts],
        }
        for n, acts in OTHER_MODULES.items()
    ]
    return Role.objects.create(name=name, guard_name=owner, country_id=1, permission=json.dumps(permission))


def test_the_list_has_one_row_per_vendor_with_latest_store_and_role():
    admin = make("admin", "admin@example.com")
    role = owned_role()
    vendor = make("supplier", "v1@example.com", "Vera", role=role.pk)
    UserBusinessDetail.objects.create(user=vendor, business_name="Old", store_name="Old store", mobile="1")
    UserBusinessDetail.objects.create(user=vendor, business_name="Vera Co", store_name="Vera shop", mobile="1")
    make("supplier", "v2@example.com", "Bob")
    make("supplier", "p@example.com", "Pan", country=2)  # other country
    make("user", "c@example.com", "Cust")  # not a vendor
    gone = make("supplier", "d@example.com", "Del")
    User.objects.filter(pk=gone.pk).update(is_deleted=True)

    body = api(admin).get("/api/v1/admin/vendors", {"orderby": "first_name", "orderto": "asc"}).json()
    assert body["paginate"] == [{"total_records": 2, "current_page_records": 2}]
    bob, vera = body["records"]
    assert (vera["business_name"], vera["store_name"], vera["role_name"], vera["role_id"]) == (
        "Vera Co",
        "Vera shop",
        "Viewer",
        role.pk,
    )
    assert bob["role_name"] is None and bob["store_name"] is None
    assert "password" not in vera and "token" not in vera
    assert api(admin, country=2).get("/api/v1/admin/vendors").json()["records"][0]["first_name"] == "Pan"


def test_search_sort_and_paging():
    admin = make("admin", "admin@example.com")
    for i, name in enumerate(["Ann", "Ben", "Cat"]):
        v = make("supplier", f"{name}@example.com", name)
        UserBusinessDetail.objects.create(user=v, business_name=f"Biz {3 - i}", store_name=f"Shop {name}", mobile="1")
    client = api(admin)
    assert [
        r["first_name"] for r in client.get("/api/v1/admin/vendors", {"keyword": "shop ben"}).json()["records"]
    ] == ["Ben"]
    assert [r["first_name"] for r in client.get("/api/v1/admin/vendors", {"keyword": "ca@"}).json()["records"]] == []
    by_biz = client.get("/api/v1/admin/vendors", {"orderby": "business_name", "orderto": "asc"}).json()["records"]
    assert [r["first_name"] for r in by_biz] == ["Cat", "Ben", "Ann"]
    page2 = client.get("/api/v1/admin/vendors", {"per_page": 2, "page": 2, "orderby": "first_name", "orderto": "asc"})
    assert [r["first_name"] for r in page2.json()["records"]] == ["Cat"]
    assert page2.json()["paginate"][0]["total_records"] == 3
    letter = client.get("/api/v1/admin/vendors", {"alphabetic_search": "B"}).json()["records"]
    assert [r["first_name"] for r in letter] == ["Ben"]
    nonsense = client.get("/api/v1/admin/vendors", {"orderby": "password; drop table"})
    assert nonsense.json()["status"] is True  # an unknown sort key falls back to id


def test_an_admin_gives_a_vendor_a_role():
    admin = make("admin", "admin@example.com")
    vendor = make("supplier", "v@example.com")
    role = owned_role("Manager", **{"Product": ["VIEW"]})
    done = api(admin).post(
        "/api/v1/admin/vendor/updateRole", {"vendor_id": vendor.pk, "role_id": role.pk}, format="json"
    )
    assert done.json() == {
        "status": True,
        "message": "Vendor role updated successfully.",
        "role_name": "Manager",
        "code": 200,
    }
    vendor.refresh_from_db()
    assert vendor.role == role.pk
    # it takes effect at once: the vendor can now read products and nothing else
    assert api(vendor).get("/api/v1/product/list").json().get("status") is not False
    assert api(vendor).get("/api/v1/roles").status_code == 403


@pytest.mark.parametrize(
    ("vendor", "role", "message"),
    [
        ("missing", "ok", "Vendor not found!"),
        ("customer", "ok", "Provided user is not a vendor (supplier)."),
        ("vendor", "missing", "Role not found!"),
        ("vendor", "builtin", "Role not found!"),  # Laravel accepted the built-in roles
        ("vendor", "abc", "The vendor id and the role id must be numbers."),
    ],
)
def test_refusals(vendor, role, message):
    admin = make("admin", "admin@example.com")
    people = {
        "missing": 99999,
        "customer": make("user", "c@example.com").pk,
        "vendor": make("supplier", "v@example.com").pk,
    }
    roles = {
        "ok": owned_role().pk,
        "missing": 88888,
        "builtin": Role.objects.create(name="admin", guard_name="", country_id=1, permission="[]").pk,
        "abc": "abc",
    }
    body = {"vendor_id": people[vendor], "role_id": roles[role]}
    if role == "abc":
        body["vendor_id"] = "abc"
    got = api(admin).post("/api/v1/admin/vendor/updateRole", body, format="json").json()
    assert got == {"status": False, "message": message, "code": 200}


def test_only_an_admin_with_the_right_may_assign_and_the_list_needs_a_role_permission():
    vendor = make("supplier", "v@example.com")
    role = owned_role()
    reader_role = owned_role("Reader", **{"Role management": ["VIEW"]})
    editor_role = owned_role("Editor", **{"Role management": ["VIEW", "EDIT"]})
    reader = make("supplier", "reader@example.com", role=reader_role.pk)
    editor = make("supplier", "editor@example.com", role=editor_role.pk)
    nobody = make("supplier", "nobody@example.com")
    body = {"vendor_id": vendor.pk, "role_id": role.pk}

    assert api(nobody).get("/api/v1/admin/vendors").status_code == 403
    assert api(reader).get("/api/v1/admin/vendors").status_code == 200
    assert api(reader).post("/api/v1/admin/vendor/updateRole", body, format="json").status_code == 403
    # a vendor with the permission still cannot hand out roles: only admins do
    got = api(editor).post("/api/v1/admin/vendor/updateRole", body, format="json").json()
    assert got["message"] == "Only an admin can give a vendor a role."
    vendor.refresh_from_db()
    assert vendor.role is None
    assert APIClient().get("/api/v1/admin/vendors").status_code == 401
