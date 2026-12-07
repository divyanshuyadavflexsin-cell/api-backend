"""What the plan forms send, checked. Messages are Laravel's wording for a required field."""

import re
from decimal import Decimal, InvalidOperation

from apps.payments.payment_gateway import MIN_CENTS

# The cycles the admin offers. Stripe has only day, week, month and year, so "every 3 months" is a month counted three
# times (the old admin sent "quarter" and "semiannual" to Stripe, which refuses them).
INTERVALS: dict[str, tuple[str, int]] = {
    "week": ("week", 1),
    "month": ("month", 1),
    "quarter": ("month", 3),
    "semiannual": ("month", 6),
    "year": ("year", 1),
}
NICKNAME_LIMIT = 50
MAX_AMOUNT = Decimal("999999.99")
_PLAN_ID = re.compile(r"^price_[A-Za-z0-9]{1,100}$")


class PlanInputError(Exception):
    """A refusal with a message that is safe to show."""


def _required(data: dict, key: str) -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if not value:
        raise PlanInputError(f"The {key} field is required.")
    return value


def _nickname(data: dict) -> str:
    nickname = _required(data, "nickname")
    if len(nickname) > NICKNAME_LIMIT:
        raise PlanInputError(f"The nickname may not be greater than {NICKNAME_LIMIT} characters.")
    return nickname


def parse_new_plan(data: dict) -> dict:
    nickname = _nickname(data)
    raw = _required(data, "amount")
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise PlanInputError("The amount must be a number.") from None
    if not amount.is_finite() or amount.as_tuple().exponent < -2:
        raise PlanInputError("The amount may have at most 2 decimal places.")
    cents = int(amount * 100)
    if cents < MIN_CENTS:
        raise PlanInputError("The amount must be at least 0.50.")
    if amount > MAX_AMOUNT:
        raise PlanInputError("The amount is too large.")
    interval = _required(data, "interval")
    if interval not in INTERVALS:
        raise PlanInputError("The selected interval is invalid.")
    stripe_interval, count = INTERVALS[interval]
    return {"nickname": nickname, "cents": cents, "interval": stripe_interval, "count": count}


def parse_plan_update(data: dict) -> dict:
    nickname = _nickname(data)
    plan_id = _required(data, "plan_id")
    if not _PLAN_ID.match(plan_id):
        raise PlanInputError("The selected plan id is invalid.")
    active = data.get("active")
    if isinstance(active, str):
        active = {"true": True, "1": True, "false": False, "0": False}.get(active.lower())
    elif isinstance(active, int) and active in (0, 1):
        active = bool(active)
    if not isinstance(active, bool):
        raise PlanInputError("The active field is required.")
    return {"nickname": nickname, "plan_id": plan_id, "active": active}
