"""Choosing which categories the storefront menus show (Laravel `create_update_sidebar_category`)."""

from django.db import transaction
from django.utils import timezone

from .models import Category, CategoryManageByAdmin

SHOWN, HIDDEN = 0, 1  # the legacy flag is inverted: status 0 = shown


def parse_ids(raw) -> list[int]:
    """Ids from what the admin sends: a list, "1,2,3" or "[1,2,3]" (Laravel stripped the brackets by hand)."""
    items = raw if isinstance(raw, list) else str(raw or "").replace("[", "").replace("]", "").split(",")
    ids = [int(str(i).strip()) for i in items if str(i).strip().lstrip("-").isdigit()]
    return list(dict.fromkeys(i for i in ids if i > 0))


@transaction.atomic
def set_menu_categories(kind: int, category_ids: list[int]) -> None:
    """Exactly these categories are shown in the menu `kind`; every other one is hidden.

    Laravel hid everything and then looped over the ids with two queries each (and did this for a request anyone
    on the internet could send). Ids that are not live categories are ignored.
    """
    now = timezone.now()
    valid = set(Category.objects.filter(pk__in=category_ids, is_deleted=False).values_list("pk", flat=True))
    rows = CategoryManageByAdmin.objects.filter(type=kind)
    rows.exclude(category_id__in=valid).update(status=HIDDEN, updated_at=now)
    rows.filter(category_id__in=valid).update(status=SHOWN, updated_at=now)
    existing = set(rows.values_list("category_id", flat=True))
    CategoryManageByAdmin.objects.bulk_create(
        [
            CategoryManageByAdmin(category_id=c, type=kind, status=SHOWN, created_at=now, updated_at=now)
            for c in sorted(valid - existing)
        ]
    )
