"""Storefront Phase 5: `most_visited_category`, the top-level categories of the header menu."""

import pytest
from rest_framework.test import APIClient

from apps.catalog.models import Category, CategoryDescription

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def make(world, name, *, parent=None, country="india", **fields):
    category = Category.objects.create(country=world[country], parent=parent, **fields)
    for code in ("en", "es"):
        CategoryDescription.objects.create(
            category=category,
            language=world[code],
            category_name=name if code == "en" else f"{name} (es)",
            slug=name.lower().replace(" ", "-"),
            description="d",
        )
    return category


def test_lists_active_top_level_categories_of_the_country_oldest_first(world):
    shirts = make(world, "Shirts")
    make(world, "Cotton", parent=shirts)  # a child is not a menu entry
    make(world, "Hidden", status=False)
    make(world, "Gone", is_deleted=True)
    make(world, "Panama only", country="panama")
    shoes = make(world, "Shoes")
    body = GUEST.post("/api/v1/most_visited_category", {}, format="json").json()
    assert body["status"] is True and body["code"] == 200
    assert body["records"] == [
        {"id": shirts.pk, "category_name": "Shirts", "parent_id": 0, "slug": "shirts"},
        {"id": shoes.pk, "category_name": "Shoes", "parent_id": 0, "slug": "shoes"},
    ]


def test_language_and_country_follow_the_request(world):
    make(world, "Shirts")
    spanish = GUEST.post("/api/v1/most_visited_category", {"language_code": "es"}, format="json").json()
    assert [r["category_name"] for r in spanish["records"]] == ["Shirts (es)"]
    panama = GUEST.post("/api/v1/most_visited_category", {}, format="json", HTTP_COUNTRY_ID="2").json()
    assert panama["records"] == []


def test_at_most_eleven_are_shown_and_paging_fields_are_ignored(world):
    for index in range(13):
        make(world, f"Category {index}")
    body = GUEST.post("/api/v1/most_visited_category", {"per_page": 2, "page": 5, "keyword": "x"}, format="json").json()
    assert len(body["records"]) == 11 and body["records"][0]["category_name"] == "Category 0"
