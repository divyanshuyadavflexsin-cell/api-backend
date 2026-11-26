"""Reading stores for the admin (Laravel `StaffController@GetStores`).

Laravel sent EVERY store of the country in one answer, each with its address, bank details, opening hours, images,
documents and staff (a handful of queries per store), and the Angular list cut the page out of that in the browser.
Here the list is paged on the server and carries only what a row shows. The full record of one store is read
separately (`store_detail.py`).
"""

from django.db.models import OuterRef, Q, QuerySet, Subquery, Value
from django.db.models.functions import Coalesce, NullIf, Trim

from apps.catalog.product_scopes import stores_visible_to
from apps.common.api import ListParams

from .models import StoreAddress

# list sort key -> column on the annotated queryset
SORT_COLUMNS = {
    "store_name": "name",
    "city": "city",
    "township": "township",
    "neighborhood": "neighborhood",
    "email": "email",
    "id": "id",
}


def _address_value(field: str, language_id: int):
    """The store's address field in the wanted language, or in any language if that one is missing (every store
    has a row per language, but a half created one may not)."""
    wanted = StoreAddress.objects.filter(store=OuterRef("pk"), language_id=language_id).values(field)[:1]
    anything = StoreAddress.objects.filter(store=OuterRef("pk")).order_by("id").values(field)[:1]
    return Subquery(wanted), Subquery(anything)


def store_queryset(*, user, country_id: int, language_id: int) -> QuerySet:
    annotations = {}
    for field, key in (
        ("store_name", "name"),
        ("city", "city"),
        ("township", "township"),
        ("neighborhood", "neighborhood"),
    ):
        wanted, anything = _address_value(field, language_id)
        # a name of only spaces counts as no name; the value is shown trimmed
        annotations[key] = Trim(Coalesce(NullIf(Trim(wanted), Value("")), Trim(anything), Value("")))
    return stores_visible_to(user).filter(country_id=country_id).annotate(**annotations)


def list_stores(
    *, user, country_id: int, language_id: int, params: ListParams, supplier_id: int | None = None, named: bool = False
) -> tuple[list[dict], int]:
    qs = store_queryset(user=user, country_id=country_id, language_id=language_id)
    if supplier_id and user.user_type in ("admin", "sub_admin"):
        qs = qs.filter(created_by=supplier_id)  # the stores of one owner (the vendor's "Stores" button)
    if named:  # a picker: a store with no name is a half created one and would show as an empty line
        qs = qs.exclude(name="")
    if params.alphabet:
        qs = qs.filter(name__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(
            Q(email__icontains=params.keyword) | Q(mobile__icontains=params.keyword) | Q(name__icontains=params.keyword)
        )
    total = qs.count()
    column = SORT_COLUMNS.get(params.order_by, "id")
    page = qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
        params.offset : params.offset + params.per_page
    ]
    return [_row(s) for s in page], total


def _row(store) -> dict:
    return {
        "id": store.pk,
        "store_name": store.name,
        "city": store.city,
        "township": store.township,
        "neighborhood": store.neighborhood,
        "email": store.email,
        "calling_code": store.calling_code,
        "mobile": store.mobile,
        "status": 1 if store.status else 0,  # 0 = saved as a draft, not finished
    }
