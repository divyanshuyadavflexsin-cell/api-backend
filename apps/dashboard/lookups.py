"""The lists the comparison filters choose from (Laravel `admin/vendor/customers`, `vendor/products`,
`get-districts-by-country`, `get-townships-by-district`, `vendor/customer-age-gender`).

Customers and products are the ones the user may see: a vendor's customer list holds only people who bought from them
(Laravel listed every customer's name and email to any signed-in user)."""

from django.db.models import Q

from apps.accounts.models import User
from apps.catalog.product_selectors import product_queryset
from apps.locations.models import District, Township
from apps.orders.order_scopes import order_items_visible_to

from .comparison import AGE_GROUPS, _ints

LIMIT = 300


def vendor_customers(user, country_id: int, *, vendor_ids, keyword: str = "") -> list[dict]:
    items = order_items_visible_to(user, country_id)
    ids = _ints(vendor_ids)
    if ids:
        items = items.filter(product__store__created_by__in=ids)
    people = User.objects.filter(pk__in=items.values("order__user_id"), is_deleted=False)
    keyword = keyword.strip()
    if keyword:
        people = people.filter(
            Q(first_name__icontains=keyword) | Q(last_name__icontains=keyword) | Q(email__icontains=keyword)
        )
    return [
        {"id": p.pk, "first_name": p.first_name or "", "last_name": p.last_name or "", "email": p.email}
        for p in people.order_by("first_name", "last_name", "id")[:LIMIT]
    ]


def vendor_products(user, country_id: int, language_id: int, *, vendor_ids, keyword: str = "") -> list[dict]:
    products = product_queryset(user=user, country_id=country_id, language_id=language_id)
    ids = _ints(vendor_ids)
    if ids:
        products = products.filter(store__created_by__in=ids)
    keyword = keyword.strip()
    if keyword:
        products = products.filter(Q(product_name__icontains=keyword) | Q(gtin__icontains=keyword))
    return [
        {"id": p.pk, "gtin": p.gtin or "", "product_name": p.product_name or ""}
        for p in products.order_by("product_name", "id")[:LIMIT]
    ]


def districts_of(country_id: int) -> list[dict]:
    rows = District.objects.filter(country_id=country_id).order_by("name").values("id", "name", "state_id")
    return list(rows)


def townships_of(district_id: int) -> list[dict]:
    return list(Township.objects.filter(district_id=district_id, is_deleted=0).order_by("name").values("id", "name"))


def demographic_options(country_id: int) -> dict:
    genders = (
        User.objects.filter(user_type="user", is_deleted=False, country_id=country_id)
        .exclude(gender__isnull=True)
        .exclude(gender="")
        .values_list("gender", flat=True)
        .distinct()
    )
    return {
        "age_groups": [name for name, _lo, _hi in AGE_GROUPS],
        "genders": sorted({g.strip().lower() for g in genders if g.strip()}),
    }
