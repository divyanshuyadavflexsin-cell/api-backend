"""Cleaning of single legacy values (pure functions, no database). Each returns the new value, or None when
the legacy value cannot be used. Callers count the None results that came from non-empty input, so every
lost value is reported."""

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

UTC = timezone.utc  # `datetime.UTC` needs Python 3.11
_ZERO = ("0000-00-00", "0000-00-00 00:00:00")
_TIME = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?\s*$")


def to_bool(value) -> bool | None:
    if value is None or value == "":
        return None
    return str(value).strip() in ("1", "True", "true")


def strip_nul(value: str) -> str:
    """PostgreSQL text cannot contain the NUL character."""
    return value.replace("\x00", "")


def parse_date(value) -> date | None:
    if value is None or isinstance(value, str) and (not value.strip() or value.strip() in _ZERO):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def parse_datetime(value) -> datetime | None:
    """Legacy timestamps are read with the MySQL session in UTC (the app ran in UTC)."""
    if value is None or isinstance(value, str) and (not value.strip() or value.strip() in _ZERO):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19] if len(text) > 10 else text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def parse_time(value) -> time | None:
    """Accepts HH:MM, H:MM, HH:MM:SS and H:MM AM/PM. Anything else (even a pasted error log) is None."""
    if value is None:
        return None
    if isinstance(value, timedelta):  # what the MySQL driver returns for TIME columns
        secs = int(value.total_seconds())
        return time(secs // 3600 % 24, secs // 60 % 60, secs % 60)
    if isinstance(value, time):
        return value
    m = _TIME.match(str(value))
    if not m:
        return None
    hour, minute, second, meridiem = int(m[1]), int(m[2]), int(m[3] or 0), (m[4] or "").lower()
    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    return time(hour, minute, second) if hour < 24 and minute < 60 and second < 60 else None


def parse_decimal(value, places: int = 2) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).strip()).quantize(Decimal(1).scaleb(-places))
    except InvalidOperation:
        return None


def parse_delivery_fee(value) -> Decimal | None:
    """`orders.delivery_fee` was text: "free" (306 rows), a number, or empty."""
    if isinstance(value, str) and value.strip().lower() == "free":
        return Decimal("0.00")
    return parse_decimal(value, 2)


def parse_id_list(value) -> tuple[list[int], int]:
    """'1,2, 3' -> ([1, 2, 3], 0). Tokens that are not numbers are counted as junk (words, 'null')."""
    if value is None or not str(value).strip():
        return [], 0
    ids, junk = [], 0
    for token in str(value).split(","):
        token = token.strip()
        if token.isdigit():
            ids.append(int(token))
        elif token:
            junk += 1
    return list(dict.fromkeys(ids)), junk


def parse_country(value, names: dict[str, int]) -> int | None:
    """`country_id` was text: '1', or sometimes the name ('India', 'panama')."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    return int(text) if text.isdigit() else names.get(text.lower())
