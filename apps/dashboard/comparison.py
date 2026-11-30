"""Compare sales between two periods for the dashboard (Laravel `salesComparison`, 1,670 lines).

Laravel's version took 5 periods named `fromOne`/`fromTwo`/`vendor_ids_1`..., answered a different shape for each
kind of comparison, ended every month on the 31st (an invalid date for most months), picked another endpoint when some
filters were set, filtered customers by age in PHP loops, and counted cancelled items in some places and not in others.

Here the request is `{granularity, periods: [{from, to, filters}]}` and the answer has one shape: for each period the
points (one for each day or month, zero when nothing happened, so two periods line up) and the totals. One query
per period adds everything up in the database. Only the order items the user may see are counted
(`order_items_visible_to`), so a vendor's comparison holds only their own sales whatever filters they send."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import CharField, Count, F, Q, QuerySet, Sum, Value
from django.db.models.functions import Concat, Lower, TruncDate, TruncMonth
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Category, ProductCategoryMapping
from apps.locations.models import Township
from apps.orders.order_scopes import order_items_visible_to

from .breakdowns import breakdowns

AGE_GROUPS = (
    ("18-25", 18, 25),
    ("26-35", 26, 35),
    ("36-45", 36, 45),
    ("46-55", 46, 55),
    ("56-65", 56, 65),
    ("66+", 66, None),
)
METRICS = (
    ("total_sales", "Total Sales"),
    ("total_orders", "Total Orders"),
    ("total_customers", "Total Customers"),
    ("total_units_sold", "Total Units Sold"),
    ("average_order_value", "Average Order Value"),
    ("cancelled_orders", "Cancelled Orders"),
    ("cancelled_amount", "Cancelled Amount"),
    ("cancelled_units", "Cancelled Units"),
)
MAX_PERIODS = 2
MAX_VENDOR_LINES = 10  # the most vendors drawn as a line each
DEFAULT_VENDOR_LINES = 5  # when none are picked: five lines, the biggest sellers first
MAX_DAYS = 366
MAX_MONTHS = 60
TREE_DEPTH = 6  # how many levels of subcategories a category filter reaches

SOLD = ~Q(status="cancelled")
CANCELLED = Q(status="cancelled")


class ComparisonError(ValueError):
    """A refusal with a message that is safe to show."""


@dataclass(frozen=True)
class Filters:
    vendor_ids: tuple[int, ...] = ()
    customer_ids: tuple[int, ...] = ()
    product_ids: tuple[int, ...] = ()
    category_id: int | None = None
    subcategory_id: int | None = None
    age_group: str | None = None
    gender: str | None = None
    state_id: int | None = None
    district_id: int | None = None
    township_id: int | None = None


def _ints(value) -> tuple[int, ...]:
    """A list of ids from a list or a comma separated text; anything that is not a positive whole number is dropped."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list | tuple):
        return ()
    return tuple(int(v) for v in value if str(v).strip().isdigit() and int(v) > 0)


def _int(value) -> int | None:
    found = _ints([value])
    return found[0] if found else None


def _text(value) -> str | None:
    text = str(value or "").strip()
    return None if text.lower() in ("", "all", "null", "none") else text


def parse_filters(raw) -> Filters:
    raw = raw if isinstance(raw, dict) else {}
    age = _text(raw.get("age_group"))
    if age is not None and age not in {name for name, _lo, _hi in AGE_GROUPS}:
        raise ComparisonError("That age group does not exist.")
    gender = _text(raw.get("gender"))
    return Filters(
        vendor_ids=_ints(raw.get("vendor_ids")),
        customer_ids=_ints(raw.get("customer_ids")),
        product_ids=_ints(raw.get("product_ids")),
        category_id=_int(raw.get("category_id")),
        subcategory_id=_int(raw.get("subcategory_id")),
        age_group=age,
        gender=gender.lower() if gender else None,
        state_id=_int(raw.get("state_id")),
        district_id=_int(raw.get("district_id")),
        township_id=_int(raw.get("township_id")),
    )


def years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def _born_between(group: str, today: date) -> Q:
    """Customers whose age today is in the group: born after `today - (hi + 1)` years and up to `today - lo` years."""
    _name, low, high = next(g for g in AGE_GROUPS if g[0] == group)
    born = Q(order__user__dob__lte=years_ago(today, low))
    return born & Q(order__user__dob__gt=years_ago(today, high + 1)) if high else born


def category_ids_under(category_id: int, country_id: int) -> list[int]:
    """The category and every subcategory below it."""
    found, frontier = {category_id}, {category_id}
    for _ in range(TREE_DEPTH):
        frontier = (
            set(
                Category.objects.filter(parent_id__in=frontier, is_deleted=False, country_id=country_id).values_list(
                    "pk", flat=True
                )
            )
            - found
        )
        if not frontier:
            break
        found |= frontier
    return list(found)


def restrict(items: QuerySet, filters: Filters, country_id: int) -> QuerySet:
    if filters.vendor_ids:
        items = items.filter(product__store__created_by__in=filters.vendor_ids)
    if filters.customer_ids:
        items = items.filter(order__user_id__in=filters.customer_ids)
    if filters.product_ids:
        items = items.filter(product_id__in=filters.product_ids)
    category = filters.subcategory_id or filters.category_id
    if category:
        mapped = ProductCategoryMapping.objects.filter(
            category_id__in=category_ids_under(category, country_id), is_deleted=False
        )
        items = items.filter(product_id__in=mapped.values("product_id"))
    if filters.age_group:
        items = items.filter(_born_between(filters.age_group, timezone.localdate()))
    if filters.gender:
        items = items.filter(order__user__gender__iexact=filters.gender)
    if filters.state_id:
        items = items.filter(order__address__state_id=filters.state_id)
    if filters.district_id:
        # An address keeps its township as text, so a district is matched by the names of its townships.
        names = Township.objects.filter(district_id=filters.district_id).values_list(Lower("name"), flat=True)
        items = items.annotate(_township=Lower("order__address__township")).filter(_township__in=list(names))
    if filters.township_id:
        name = Township.objects.filter(pk=filters.township_id).values_list("name", flat=True).first()
        items = items.filter(order__address__township__iexact=name) if name else items.none()
    return items


def _day(value, label: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ComparisonError(f"The {label} date does not match the format Y-m-d.") from None


def window(raw_from, raw_to, granularity: str) -> tuple[date, date]:
    first, last = _day(raw_from, "start"), _day(raw_to, "end")
    if last < first:
        raise ComparisonError("The end date must be a date after or equal to the start date.")
    if granularity == "day" and (last - first).days >= MAX_DAYS:
        raise ComparisonError(f"A comparison by day covers at most {MAX_DAYS} days.")
    if granularity == "month" and (last.year - first.year) * 12 + last.month - first.month >= MAX_MONTHS:
        raise ComparisonError(f"A comparison by month covers at most {MAX_MONTHS // 12} years.")
    return first, last


def _keys(first: date, last: date, granularity: str) -> list[date]:
    if granularity == "day":
        return [first + timedelta(days=n) for n in range((last - first).days + 1)]
    months, cursor = [], first.replace(day=1)
    while cursor <= last:
        months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return months


def _number(value) -> float:
    return float(round(Decimal(value or 0), 2))


def _figures(row: dict) -> dict:
    sales, orders = _number(row.get("sales")), row.get("orders") or 0
    return {
        "total_sales": sales,
        "total_orders": orders,
        "total_customers": row.get("customers") or 0,
        "total_units_sold": row.get("units") or 0,
        "average_order_value": round(sales / orders, 2) if orders else 0,
        "cancelled_orders": row.get("lost_orders") or 0,
        "cancelled_amount": _number(row.get("lost_amount")),
        "cancelled_units": row.get("lost_units") or 0,
    }


def _sums() -> dict:
    return {
        "sales": Sum("price", filter=SOLD),
        "orders": Count("order_id", distinct=True, filter=SOLD),
        "customers": Count("order__user_id", distinct=True, filter=SOLD),
        "units": Sum("quantity", filter=SOLD),
        "lost_orders": Count("order_id", distinct=True, filter=CANCELLED),
        "lost_amount": Sum("price", filter=CANCELLED),
        "lost_units": Sum("quantity", filter=CANCELLED),
    }


def _in_window(items: QuerySet, first: date, last: date) -> QuerySet:
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first, time.min), tz)
    end = timezone.make_aware(datetime.combine(last + timedelta(days=1), time.min), tz)
    return items.filter(order__created_at__gte=start, order__created_at__lt=end)


def _top_vendors(windows: list[QuerySet], count: int) -> list[int]:
    """The vendors with the most sales over all the periods together (so every period draws the same vendors)."""
    totals: dict[int, float] = {}
    for items in windows:
        rows = (
            items.filter(SOLD)
            .annotate(vendor=F("product__store__created_by"))
            .order_by()
            .values("vendor")
            .annotate(sales=Sum("price"))
        )
        for r in rows:
            totals[r["vendor"]] = totals.get(r["vendor"], 0) + _number(r["sales"])
    return sorted(totals, key=lambda v: (-totals[v], v))[:count]


def _first_vendors(country_id: int, count: int) -> list[int]:
    """The first active vendors of the country by id (the old dashboard drew these when none was picked)."""
    return list(
        User.objects.filter(user_type="supplier", is_deleted=False, status=1, country_id=country_id)
        .order_by("id")
        .values_list("pk", flat=True)[:count]
    )


def _vendor_series(items: QuerySet, keys: list[date], granularity: str, vendor_ids: list[int]) -> list[dict]:
    """The same points for each of the given vendors on their own (zeros for one that sold nothing), one line each."""
    bucket = TruncDate("order__created_at") if granularity == "day" else TruncMonth("order__created_at")
    rows = (
        items.filter(product__store__created_by__in=vendor_ids)
        .annotate(vendor=F("product__store__created_by"), bucket=bucket)
        .order_by()
        .values("vendor", "bucket")
        .annotate(**_sums())
    )
    per_vendor: dict[int, dict] = {v: {} for v in vendor_ids}
    for r in rows:
        key = r["bucket"].date() if isinstance(r["bucket"], datetime) else r["bucket"]
        per_vendor[r["vendor"]][key] = r
    names = dict(
        User.objects.filter(pk__in=vendor_ids).values_list(
            "pk", Concat("first_name", Value(" "), "last_name", output_field=CharField())
        )
    )
    return [
        {
            "vendor_id": v,
            "name": (names.get(v) or "").strip() or f"Vendor {v}",
            "points": [
                {
                    "date": k.isoformat() if granularity == "day" else k.strftime("%Y-%m"),
                    **_figures(per_vendor[v].get(k, {})),
                }
                for k in keys
            ],
        }
        for v in vendor_ids
    ]


def _one_period(
    index: int,
    items: QuerySet,
    first: date,
    last: date,
    granularity: str,
    *,
    language_id: int,
    by_vendor: bool,
    vendor_lines: list[int],
) -> dict:
    items = _in_window(items, first, last)
    bucket = TruncDate("order__created_at") if granularity == "day" else TruncMonth("order__created_at")
    rows = {
        (r["bucket"].date() if isinstance(r["bucket"], datetime) else r["bucket"]): r
        for r in items.annotate(bucket=bucket).order_by().values("bucket").annotate(**_sums())
    }
    points = [
        {"date": key.isoformat() if granularity == "day" else key.strftime("%Y-%m"), **_figures(rows.get(key, {}))}
        for key in _keys(first, last, granularity)
    ]
    period = {
        "index": index,
        "from": first.isoformat(),
        "to": last.isoformat(),
        "points": points,
        "totals": _figures(items.order_by().aggregate(**_sums())),
        "breakdowns": breakdowns(
            items.filter(SOLD), language_id=language_id, today=timezone.localdate(), by_vendor=by_vendor
        ),
    }
    if vendor_lines:
        period["vendor_series"] = _vendor_series(items, _keys(first, last, granularity), granularity, vendor_lines)
    return period


def _vendor_lines(spans: list, country_id: int) -> list[list[int]]:
    """The vendors each period draws a line for, as the Laravel dashboard did: the vendors picked for the period, else
    the ones picked for the other, else five: the ones that sold the most,
    then the first active vendors to make up the five. Every period draws the same ones when it can."""
    picked = [list(filters.vendor_ids)[:MAX_VENDOR_LINES] for _f, _l, filters, _i in spans]
    fallback = next((p for p in picked if p), None)
    if fallback is None:
        sellers = _top_vendors(
            [_in_window(items, first, last) for first, last, _f, items in spans], DEFAULT_VENDOR_LINES
        )
        # Fewer than five sold: the first active vendors fill the rest, so there are always five lines as before.
        others = [v for v in _first_vendors(country_id, DEFAULT_VENDOR_LINES + len(sellers)) if v not in sellers]
        fallback = (sellers + others)[:DEFAULT_VENDOR_LINES]
    return [p or fallback for p in picked]


def compare(
    user: User, country_id: int, *, granularity: str, periods: list, language_id: int = 1, split_by_vendor: bool = False
) -> dict:
    if granularity not in ("day", "month"):
        raise ComparisonError("The comparison is by day or by month.")
    if not isinstance(periods, list) or not 1 <= len(periods) <= MAX_PERIODS:
        raise ComparisonError(f"Send one or two periods (at most {MAX_PERIODS}).")
    visible = order_items_visible_to(user, country_id)
    sees_all = user.user_type in ("admin", "sub_admin")
    spans = []
    for period in periods:
        period = period if isinstance(period, dict) else {}
        filters = parse_filters(period.get("filters"))
        first, last = window(period.get("from"), period.get("to"), granularity)
        spans.append((first, last, filters, restrict(visible, filters, country_id)))
    lines = _vendor_lines(spans, country_id) if sees_all and split_by_vendor else [[] for _ in spans]
    result = [
        _one_period(
            index,
            items,
            first,
            last,
            granularity,
            language_id=language_id,
            by_vendor=sees_all,
            vendor_lines=lines[index - 1],
        )
        for index, (first, last, _filters, items) in enumerate(spans, 1)
    ]
    scope = "All vendors" if sees_all else "Your store only"
    return {
        "granularity": granularity,
        "scope": scope,
        "metrics": [{"value": v, "label": n} for v, n in METRICS],
        "periods": result,
    }
