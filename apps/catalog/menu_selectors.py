"""Which categories the storefront shows in its dropdown menu (type 0) and side navigation (type 1).

The table `category_manage_by_admin` keeps an inverted flag: status 0 means "shown", 1 means "hidden". That is kept
(the data and the storefront rely on it) but only this module and `menu_services` know about it.
"""

from .category_selectors import category_queryset
from .models import CategoryManageByAdmin

DROPDOWN, SIDEBAR = 0, 1
SIDEBAR_ROOT_LIMIT = 10  # Laravel showed at most ten top-level categories in the side navigation


def shown_ids(kind: int) -> set[int]:
    return set(CategoryManageByAdmin.objects.filter(type=kind, status=0).values_list("category_id", flat=True))


def _by_parent(country_id: int, language_id: int) -> dict[int | None, list[dict]]:
    """Every live category of the country with its name and slug, grouped by parent."""
    from .models import CategoryDescription

    rows = list(
        category_queryset(country_id=country_id, language_id=language_id)
        .order_by("id")
        .values("id", "parent_id", "category_name")
    )
    slugs = dict(
        CategoryDescription.objects.filter(
            language_id=language_id, category_id__in=[r["id"] for r in rows]
        ).values_list("category_id", "slug")
    )
    grouped: dict[int | None, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r["parent_id"], []).append({**r, "slug": slugs.get(r["id"])})
    return grouped


def dropdown_categories(*, country_id: int, language_id: int) -> list[dict]:
    """Top-level categories with their direct children, each flagged `check` when shown in the dropdown."""
    groups, shown = _by_parent(country_id, language_id), shown_ids(DROPDOWN)
    return [
        {
            "category_id": root["id"],
            "check": root["id"] in shown,
            "category_name": root["category_name"],
            "sub_category": [
                {"category_id": c["id"], "category_name": c["category_name"], "check": c["id"] in shown}
                for c in groups.get(root["id"], [])
            ],
        }
        for root in groups.get(None, [])
    ]


def sidebar_categories(*, country_id: int, language_id: int) -> list[dict]:
    """The first ten top-level categories with all their descendants, flagged `check` when shown in the sidebar."""
    groups, shown = _by_parent(country_id, language_id), shown_ids(SIDEBAR)

    def node(row: dict, seen: frozenset[int]) -> dict:
        below = [] if row["id"] in seen else groups.get(row["id"], [])  # a loop in the data cannot recurse forever
        return {
            "category_name": row["category_name"],
            "slug": row["slug"],
            "id": row["id"],
            "check": row["id"] in shown,
            "sub_category": [node(c, seen | {row["id"]}) for c in below],
        }

    return [node(r, frozenset()) for r in groups.get(None, [])[:SIDEBAR_ROOT_LIMIT]]
