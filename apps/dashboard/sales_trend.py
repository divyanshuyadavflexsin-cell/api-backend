"""Sales and cancellations over time for the dashboard chart (Laravel `salesCancellationReport`).

Laravel pulled every order item into PHP and grouped them there, for the whole database. Here one query adds the items
up per day in the database (only the items the user may see), and the years, months and ISO weeks are rolled up from
the days. A cancelled item counts as cancelled and never as a sale. An item's stored price is its whole line."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounts.models import User
from apps.orders.order_scopes import order_items_visible_to

MAX_DAYS = 3660  # ten years


class TrendError(ValueError):
    """A refusal with a message that is safe to show."""


def _day(value: str | None, name: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise TrendError(f"The {name} does not match the format Y-m-d.") from None


def _amount(value) -> float:
    return float(round(Decimal(value or 0), 2))


def _rolled(days: dict[date, tuple[Decimal, int]], key) -> dict:
    out: dict = defaultdict(lambda: [Decimal("0"), 0])
    for day, (amount, count) in days.items():
        bucket = out[key(day)]
        bucket[0] += amount
        bucket[1] += count
    return out


def _week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def sales_cancellation_report(user: User, country_id: int, *, start, end, vendor_id=None, store_id=None) -> dict:
    first, last = _day(start, "start date"), _day(end, "end date")
    if first and last and last < first:
        raise TrendError("The end date must be a date after or equal to the start date.")
    if first and last and (last - first).days > MAX_DAYS:
        raise TrendError("The report covers at most ten years.")
    items = order_items_visible_to(user, country_id)
    tz = timezone.get_current_timezone()
    if first:
        items = items.filter(created_at__gte=timezone.make_aware(datetime.combine(first, time.min), tz))
    if last:
        until = datetime.combine(last + timedelta(days=1), time.min)
        items = items.filter(created_at__lt=timezone.make_aware(until, tz))
    if str(vendor_id or "").isdigit():
        items = items.filter(product__store__created_by=int(vendor_id))
    if str(store_id or "").isdigit():
        items = items.filter(product__store_id=int(store_id))

    cancelled = Q(status="cancelled")
    rows = (
        items.exclude(created_at=None)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(
            sold=Sum("price", filter=~cancelled),
            sold_count=Count("id", filter=~cancelled),
            lost=Sum("price", filter=cancelled),
            lost_count=Count("id", filter=cancelled),
        )
    )
    sales = {r["day"]: (r["sold"] or Decimal("0"), r["sold_count"]) for r in rows}
    lost = {r["day"]: (r["lost"] or Decimal("0"), r["lost_count"]) for r in rows}

    def series(days, key, amount_name, label):
        return [
            {label: k, amount_name: _amount(v[0]), "count": v[1]} for k, v in sorted(_rolled(days, key).items()) if v[1]
        ]

    def block(label, key, extra=None):
        def build(days, amount_name):
            out = series(days, key, amount_name, label)
            return [extra(r) | r for r in out] if extra else out

        return {"sales": build(sales, "sales_amount"), "cancelled": build(lost, "cancelled_amount")}

    def month_name(row):
        return {"month_name": date.fromisoformat(row["month"] + "-01").strftime("%B %Y")}

    def week_span(row):
        year, week = row["week"].split("-W")
        monday = date.fromisocalendar(int(year), int(week), 1)
        return {"week_start": monday.isoformat(), "week_end": (monday + timedelta(days=6)).isoformat()}

    total_sales = sum((a for a, _ in sales.values()), Decimal("0"))
    total_cancelled = sum((a for a, _ in lost.values()), Decimal("0"))
    return {
        "summary": {
            "total_sales_amount": _amount(total_sales),
            "total_cancelled_amount": _amount(total_cancelled),
            "net_sales_amount": _amount(total_sales - total_cancelled),
            "cancellation_rate": _amount(total_cancelled / total_sales * 100) if total_sales > 0 else 0,
        },
        "by_year": block("year", lambda d: str(d.year)),
        "by_month": block("month", lambda d: d.strftime("%Y-%m"), month_name),
        "by_week": block("week", _week_key, week_span),
    }


def vendors_for_filter(user: User, country_id: int) -> list[dict]:
    """The vendors an admin may pick in the dashboard filters (Laravel `vendor/list-by-country`)."""
    if user.user_type not in ("admin", "sub_admin"):
        return []
    # As in Laravel: a vendor belongs to the country on their own account (not to wherever their stores are).
    vendors = User.objects.filter(user_type="supplier", is_deleted=False, country_id=country_id).order_by(
        "first_name", "id"
    )
    return [
        {"id": v.pk, "name": f"{v.first_name or ''} {v.last_name or ''}".strip(), "email": v.email} for v in vendors
    ]
