import json

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.catalog.menu_services import parse_ids
from apps.catalog.models import CategoryManageByAdmin

from .test_attributes import api, make_user
from .test_categories import category

pytestmark = pytest.mark.django_db


def shown(kind):
    return set(CategoryManageByAdmin.objects.filter(type=kind, status=0).values_list("category_id", flat=True))


def test_ids_are_read_from_a_list_or_text():
    assert parse_ids("1,2, 3") == [1, 2, 3]
    assert parse_ids("[4,5]") == [4, 5]
    assert parse_ids([6, "7", "x", -1, 6]) == [6, 7]
    assert parse_ids("") == []


def test_storefront_reads_the_menus_without_signing_in(world):
    root = category(world, "Root")
    kid = category(world, "Kid", parent=root)
    category(world, "Panama root", country="panama")
    CategoryManageByAdmin.objects.create(
        category=kid, type=0, status=0, created_at=timezone.now(), updated_at=timezone.now()
    )

    drop = APIClient().post("/api/v1/dropdown_category", {}, format="json").json()["records"]
    assert [r["category_name"] for r in drop] == ["Root"]
    assert drop[0]["check"] is False and drop[0]["sub_category"] == [
        {"category_id": kid.pk, "category_name": "Kid", "check": True}
    ]

    side = APIClient().post("/api/v1/sidebar_category", {}, format="json").json()["records"]
    assert side[0]["id"] == root.pk and side[0]["sub_category"][0]["id"] == kid.pk
    other = APIClient().post("/api/v1/dropdown_category", {}, format="json", HTTP_COUNTRY_ID="2").json()["records"]
    assert [r["category_name"] for r in other] == ["Panama root"]


def test_saving_shows_exactly_the_chosen_categories(world):
    a, b, c = (category(world, n) for n in "ABC")
    client = api(make_user())
    res = client.post(
        "/api/v1/create_update_sidebar_category", {"category_id": f"{a.pk},{b.pk}", "type": "0"}, format="json"
    )
    assert res.json()["status"] is True and shown(0) == {a.pk, b.pk}
    client.post("/api/v1/create_update_sidebar_category", {"category_id": [b.pk, c.pk, 9999], "type": 0}, format="json")
    assert shown(0) == {b.pk, c.pk}  # a hidden again, unknown id ignored
    assert CategoryManageByAdmin.objects.filter(type=0, category_id=a.pk).count() == 1  # hidden, not duplicated
    assert shown(1) == set()  # the other menu is untouched


def test_validation_messages(world):
    client = api(make_user())
    assert (
        client.post("/api/v1/create_update_sidebar_category", {"type": "0"}, format="json").json()["message"]
        == "The category id field is required."
    )
    assert (
        client.post("/api/v1/create_update_sidebar_category", {"category_id": "1"}, format="json").json()["message"]
        == "The type field is required."
    )
    assert (
        client.post("/api/v1/create_update_sidebar_category", {"category_id": "1", "type": "7"}, format="json").json()[
            "message"
        ]
        == "The selected type is invalid."
    )


def test_changing_a_menu_needs_the_permission(world):
    a = category(world, "A")
    body = {"category_id": str(a.pk), "type": "0"}
    assert (
        APIClient().post("/api/v1/create_update_sidebar_category", body, format="json").status_code == 401
    )  # was open to anyone
    assert (
        api(make_user("user", "c@example.com"))
        .post("/api/v1/create_update_sidebar_category", body, format="json")
        .status_code
        == 403
    )

    perm = [{"name": "Category Management", "is_checked": True, "permission": [{"name": "EDIT", "is_checked": True}]}]
    staff = make_user("staff", "s@example.com")
    staff.role = Role.objects.create(name="menus", permission=json.dumps(perm)).pk
    staff.save()
    assert api(staff).post("/api/v1/create_update_sidebar_category", body, format="json").json()["status"] is True
    assert shown(0) == {a.pk}
