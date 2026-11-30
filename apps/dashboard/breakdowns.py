"""Where the sales of a period came from: by category, vendor, gender, age group, state and product.

Each breakdown groups the sold (not cancelled) order items of one period by one thing, in one query, and keeps the
largest few, folding the rest into "Others", so the figures always add up to the period's totals. A product counts under
one category only (its first mapping), so category figures are not counted twice."""

from datetime import date

from django.db.models import Case, Count, F, OuterRef, Q, QuerySet, Subquery, Sum, Value, When
from django.db.models.functions import Lower

from apps.catalog.models import CategoryDescription, ProductCategoryMapping, ProductDescription
from apps.catalog.product_selectors import english_first
from apps.vendors.models import StoreAddress

TOP = 7
UNKNOWN = "Not specified"
OTHERS = "Others"


def _age_label(today: date) -> Case:
    from .comparison import AGE_GROUPS, years_ago

    whens = []
    for name, low, high in AGE_GROUPS:
        born = Q(order__user__dob__lte=years_ago(today, low))
        if high:
            born &= Q(order__user__dob__gt=years_ago(today, high + 1))
        whens.append(When(born, then=Value(name)))
    return Case(*whens, default=Value(UNKNOWN))


def _rows(items: QuerySet, expression, *, top: int) -> list[dict]:
    grouped = (
        items.annotate(_label=expression)
        .order_by()
        .values("_label")
        .annotate(sales=Sum("price"), orders=Count("order_id", distinct=True), units=Sum("quantity"))
        .order_by("-sales", "_label")
    )
    rows = [
        {
            "label": str(r["_label"] or UNKNOWN),
            "sales": float(round(r["sales"] or 0, 2)),
            "orders": r["orders"] or 0,
            "units": r["units"] or 0,
        }
        for r in grouped
    ]
    if len(rows) > top:
        rest = rows[top:]
        rows = rows[:top] + [
            {
                "label": OTHERS,
                "sales": round(sum(r["sales"] for r in rest), 2),
                "orders": sum(r["orders"] for r in rest),
                "units": sum(r["units"] for r in rest),
            }
        ]
    return rows


def breakdowns(sold: QuerySet, *, language_id: int, today: date, by_vendor: bool) -> dict:
    """`sold` is the period's order items without the cancelled ones."""
    first_category = Subquery(
        ProductCategoryMapping.objects.filter(product=OuterRef("product_id"), is_deleted=False)
        .order_by("id")
        .values("category_id")[:1]
    )
    category_name = english_first(CategoryDescription, language_id, "category_name", category=OuterRef("_category"))
    store_name = english_first(StoreAddress, language_id, "store_name", store=OuterRef("product__store_id"))
    product_name = english_first(ProductDescription, language_id, "product_name", product=OuterRef("product_id"))

    result = {
        "category": _rows(sold.annotate(_category=first_category), category_name, top=TOP),
        "gender": [{**r, "label": r["label"].capitalize()} for r in _rows(sold, Lower("order__user__gender"), top=TOP)],
        "age_group": _rows(sold, _age_label(today), top=TOP),
        "state": _rows(sold, F("order__address__state__name"), top=TOP),
        "product": _rows(sold, product_name, top=10),
    }
    if by_vendor:
        result["vendor"] = _rows(sold, store_name, top=TOP)
    return result
