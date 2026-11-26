"""Orders and sales reports for the admin (Laravel `OrdersReport` and `SalesReport`).

Laravel's two reports returned the same page of orders (the sales one added up only the 10 rows of the page, and
cancelled orders counted as sales); no screen ever showed them. Here both read the order items the user may see
(`order_items_visible_to`, so a vendor's report only holds their own products), count a cancelled item as cancelled
and not as a sale, and add up the whole date range, not the page."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounts.models import User
from apps.common.api import ListParams, laravel_datetime
from apps.payments.models import Payment

from .order_scopes import order_items_visible_to
from .order_selectors import english_id, full_name, money, visible_items

MAX_DAYS = 366
CANCELLED = Q(status="cancelled")
LINE = F("price")  # what the customer paid for the line: the stored price already covers the quantity


class ReportError(ValueError):
    """A refusal with a message that is safe to show."""


def date_range(from_date: str | None, to_date: str | None) -> tuple[datetime, datetime, date, date]:
    """The range asked for (default: the first of this month to today), as aware datetimes [start, end)."""
    today = timezone.localdate()
    try:
        first = date.fromisoformat(from_date) if from_date else today.replace(day=1)
        last = date.fromisoformat(to_date) if to_date else today
    except ValueError:
        raise ReportError("The date does not match the format Y-m-d.") from None
    if last < first:
        raise ReportError("The to date must be a date after or equal to the from date.")
    if (last - first).days >= MAX_DAYS:
        raise ReportError(f"The report covers at most {MAX_DAYS} days.")
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first, time.min), tz)
    end = timezone.make_aware(datetime.combine(last + timedelta(days=1), time.min), tz)
    return start, end, first, last


def _items_in(user, country_id: int, start, end):
    return order_items_visible_to(user, country_id).filter(order__created_at__gte=start, order__created_at__lt=end)


def _summary(items) -> dict:
    sold = items.exclude(CANCELLED)
    totals = sold.aggregate(amount=Sum(LINE), units=Sum("quantity"), lines=Count("id"))
    return {
        "orders": items.values("order_id").distinct().count(),
        "items": totals["lines"] or 0,
        "units": totals["units"] or 0,
        "amount": money(totals["amount"] or Decimal("0")),
        "cancelled_items": items.filter(CANCELLED).count(),
    }


def orders_report(*, user, country_id: int, from_date, to_date, params: ListParams | None) -> dict:
    """One row for each order with items the user may see. `params` None gives every row (the CSV export)."""
    start, end, first, last = date_range(from_date, to_date)
    items = _items_in(user, country_id, start, end)
    grouped = (
        items.values("order_id")
        .annotate(
            line_count=Count("id"),
            units=Sum("quantity"),
            amount=Sum(LINE, filter=~CANCELLED),
            cancelled=Count("id", filter=CANCELLED),
        )
        .order_by("-order_id")
    )
    total = grouped.count()
    rows = list(grouped if params is None else grouped[params.offset : params.offset + params.per_page])
    orders = {o.pk: o for o in _orders(items, [r["order_id"] for r in rows])}
    customers = {u.pk: u for u in User.objects.filter(pk__in={o.user_id for o in orders.values()})}
    payments = {p.pk: p for p in Payment.objects.filter(pk__in={o.payment_id for o in orders.values()})}
    records = []
    for r in rows:
        order = orders[r["order_id"]]
        payment = payments.get(order.payment_id)
        records.append(
            {
                "order_id": order.pk,
                "custom_order_id": order.custom_order_id,
                "ordered_at": laravel_datetime(order.created_at),
                "customer_name": full_name(customers.get(order.user_id)),
                "payment_type": payment.payment_type if payment else None,
                "is_self_pickup": bool(order.is_self_pickup),
                "items": r["line_count"],
                "units": r["units"] or 0,
                "amount": money(r["amount"] or Decimal("0")),
                "cancelled_items": r["cancelled"],
                "currency": order.currency,
            }
        )
    return {"records": records, "total": total, "summary": _summary(items), "from_date": first, "to_date": last}


def _orders(items, order_ids):
    from .models import Order

    return Order.objects.filter(pk__in=order_ids)


def sales_report(*, user, country_id: int, from_date, to_date, top: int = 10) -> dict:
    """What was sold in the range: totals, the sales of each day and the best selling products."""
    start, end, first, last = date_range(from_date, to_date)
    items = _items_in(user, country_id, start, end)
    sold = items.exclude(CANCELLED)
    daily = (
        sold.annotate(day=TruncDate("order__created_at"))
        .values("day")
        .annotate(orders=Count("order_id", distinct=True), units=Sum("quantity"), amount=Sum(LINE))
        .order_by("day")
    )
    english = english_id()
    best = list(
        visible_items(user, country_id, english)
        .filter(order__created_at__gte=start, order__created_at__lt=end)
        .exclude(CANCELLED)
        .values("product_id", "product_name")
        .annotate(units=Sum("quantity"), amount=Sum(LINE))
        .order_by("-amount", "product_id")[:top]
    )
    return {
        "summary": _summary(items),
        "daily": [
            {
                "date": d["day"].isoformat(),
                "orders": d["orders"],
                "units": d["units"] or 0,
                "amount": money(d["amount"]),
            }
            for d in daily
        ],
        "top_products": [
            {
                "product_id": b["product_id"],
                "name": b["product_name"],
                "units": b["units"],
                "amount": money(b["amount"]),
            }
            for b in best
        ],
        "from_date": first,
        "to_date": last,
    }
