"""Where the sales of a period came from: by category, vendor, gender, age group, state and product.

Each breakdown groups the sold (not cancelled) order items of one period by one thing, in one query, and keeps the
largest few, folding the rest into "Others", so the figures always add up to the period's totals. A product counts under
one category only (its first mapping), so category figures are not counted twice."""

from datetime import date

from django.db.models import Case, Count, F, IntegerField, OuterRef, Q, QuerySet, Subquery, Sum, Value, When
from django.db.models.functions import Lower

from apps.accounts.models import User
from apps.catalog.models import CategoryDescription, ProductCategoryMapping, ProductDescription

TOP = 7
PRODUCTS = 10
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


def _figures(row: dict, label: str) -> dict:
    return {
        "label": label,
        "sales": float(round(row["sales"] or 0, 2)),
        "orders": row["orders"] or 0,
        "units": row["units"] or 0,
    }


_SUMS = {"sales": Sum("price"), "orders": Count("order_id", distinct=True), "units": Sum("quantity")}


def _rows(items: QuerySet, key, *, top: int, names=None) -> list[dict]:
    """The `top` biggest groups by sales, and the rest as "Others".

    Groups are made by `key` (an id, or a short text) and cut in the database, so the number of products or vendors
    that sold does not matter: only `top` rows come back, then one more query adds up everything else. `names` turns
    the keys of those few rows into labels (one query for them all), so no name is looked up for the many."""
    keyed = items.annotate(_key=key).order_by()
    biggest = list(keyed.values("_key").annotate(**_SUMS).order_by("-sales", "_key")[:top])
    labels = names([r["_key"] for r in biggest]) if names else {}
    rows = [_figures(r, str(labels.get(r["_key"]) or r["_key"] or UNKNOWN)) for r in biggest]
    keys = [r["_key"] for r in biggest]
    left_out = Q(_key__in=[k for k in keys if k is not None])
    if None in keys:
        left_out |= Q(_key__isnull=True)
    rest = keyed.exclude(left_out).aggregate(**_SUMS) if len(biggest) == top else None
    if rest and rest["orders"]:
        rows.append(_figures(rest, OTHERS))
    return rows


def _names(model, language_id: int, link: str, column: str):
    """A function from ids to the names in the wanted language (else in any other), for just those ids."""

    def lookup(ids: list) -> dict:
        prefer = Case(When(language_id=language_id, then=Value(0)), default=Value(1), output_field=IntegerField())
        found: dict = {}
        rows = model.objects.filter(**{f"{link}__in": [i for i in ids if i is not None]}).order_by(prefer, "id")
        for key, name in rows.values_list(link, column):
            found.setdefault(key, name)
        return found

    return lookup


def _vendor_names(ids: list) -> dict:
    people = User.objects.filter(pk__in=[i for i in ids if i is not None])
    return {
        u.pk: f"{u.first_name or ''} {u.last_name or ''}".strip() or u.email
        for u in people.only("first_name", "last_name", "email")
    }


def breakdowns(sold: QuerySet, *, language_id: int, today: date, by_vendor: bool) -> dict:
    """`sold` is the period's order items without the cancelled ones."""
    first_category = Subquery(
        ProductCategoryMapping.objects.filter(product=OuterRef("product_id"), is_deleted=False)
        .order_by("id")
        .values("category_id")[:1]
    )
    result = {
        "category": _rows(
            sold.annotate(_category=first_category),
            F("_category"),
            top=TOP,
            names=_names(CategoryDescription, language_id, "category_id", "category_name"),
        ),
        "gender": [{**r, "label": r["label"].capitalize()} for r in _rows(sold, Lower("order__user__gender"), top=TOP)],
        "age_group": _rows(sold, _age_label(today), top=TOP),
        "state": _rows(sold, F("order__address__state__name"), top=TOP),
        # By product id, not by name: two products can share a name.
        "product": _rows(
            sold,
            F("product_id"),
            top=PRODUCTS,
            names=_names(ProductDescription, language_id, "product_id", "product_name"),
        ),
    }
    if by_vendor:
        result["vendor"] = _rows(sold, F("product__store__created_by"), top=TOP, names=_vendor_names)
    return result
