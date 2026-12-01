"""When a recurring promo code is active (Laravel `PromoCodeResource::getNextSchedules`)."""

import calendar
from datetime import date, datetime, time, timedelta

# The steps the old panel knew by name. Any other recurrence (the admin can add their own) steps by its `days`.
MONTHS = {"monthly": 1, "bimonthly": 2, "quarterly": 3, "four-monthly": 4, "biannually": 6, "annually": 12}
DAYS = {"daily": 1, "weekly": 7, "biweekly": 14}


def add_months(day: date, months: int) -> date:
    """`day` plus whole months; a 31st that does not exist in the target month becomes that month's last day."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def next_schedules(promo, custom_days: dict[str, int], today: date, count: int = 50) -> list[dict]:
    """Up to `count` windows of `recurring_days` days (at least one) that start every recurrence step, beginning today
    when the promo has already started, and stopping at its end date."""
    if not promo.start_date or not promo.recurrence:
        return []
    key = promo.recurrence.strip().lower()
    if key in MONTHS:
        step = ("months", MONTHS[key])
    elif key in DAYS:
        step = ("days", DAYS[key])
    elif key in custom_days:
        step = ("days", max(1, custom_days[key]))
    else:
        return []
    last = promo.end_date.date() if promo.end_date else None
    length = max(1, promo.recurring_days or 1)
    first = max(promo.start_date.date(), today)
    out = []
    for i in range(count):
        start = add_months(first, step[1] * i) if step[0] == "months" else first + timedelta(days=step[1] * i)
        if last and start > last:
            break
        end = start + timedelta(days=length - 1)
        if last and end > last:
            end = last
        out.append(
            {
                "start": datetime.combine(start, time.min).strftime("%Y-%m-%d %H:%M:%S"),
                "end": datetime.combine(end, time(23, 59, 59)).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return out
