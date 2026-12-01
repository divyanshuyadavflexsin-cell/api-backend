"""Reading `payment_method/update` and `make-default-payment-method` (storefront Phase 4)."""

from datetime import date

from apps.common.messages import required
from apps.common.storefront import ascii_int, body, clean_text

TEXT_LIMITS = {
    "name": 255,
    "phone": 50,
    "city": 100,
    "state": 100,
    "country": 10,
    "postal_code": 20,
    "line1": 255,
    "line2": 255,
}
MAX_ID = 255


class InputError(ValueError):
    """A message already in the shopper's language."""


def _text(raw, limit: int) -> str:
    return clean_text(str(raw)).strip()[:limit] if raw not in (None, "") and not isinstance(raw, (dict, list)) else ""


def card_id(raw, language: str, label: str = "payment method") -> str:
    text = _text(raw, MAX_ID + 1)
    if not text:
        raise InputError(required(label, language))
    if len(text) > MAX_ID or not text.isascii() or any(c.isspace() for c in text):
        raise InputError(_say("The payment method is invalid.", language))
    return text


def _say(text: str, language: str) -> str:
    from apps.common.messages import say

    return say(text, language)


def parse_update(request, language: str) -> dict:
    data = body(request)
    payment_method = card_id(data.get("payment_method"), language)
    billing: dict[str, str] = {}
    for field, limit in TEXT_LIMITS.items():
        text = _text(data.get(field), limit + 1)
        if len(text) > limit:
            raise InputError(_say(f"The {field.replace('_', ' ')} is too long.", language))
        if text:
            billing[field] = text
    email = _text(data.get("email"), 255)
    if email:
        if "@" not in email or any(c.isspace() for c in email):
            raise InputError(_say("The email must be a valid email address.", language))
        billing["email"] = email
    expiry: dict[str, int] = {}
    month_raw, year_raw = data.get("exp_month"), data.get("exp_year")
    if month_raw not in (None, ""):
        month = ascii_int(month_raw)
        if month is None or not 1 <= month <= 12:
            raise InputError(_say("The exp month must be between 1 and 12.", language))
        expiry["exp_month"] = month
    if year_raw not in (None, ""):
        year = ascii_int(year_raw)
        this_year = date.today().year
        if year is None or not this_year <= year <= this_year + 30:
            raise InputError(_say("The exp year is invalid.", language))
        expiry["exp_year"] = year
    if bool(expiry.get("exp_month")) != bool(expiry.get("exp_year")):
        raise InputError(_say("The exp month and exp year must be sent together.", language))
    subscription = _text(data.get("subscription_id"), MAX_ID + 1)
    raw_default = data.get("set_default", False)
    set_default = (
        raw_default is True
        or (isinstance(raw_default, str) and raw_default.strip().lower() in {"1", "true", "yes", "on"})
        or raw_default == 1
    )
    return {
        "payment_method": payment_method,
        "billing": billing,
        "expiry": expiry,
        "subscription_id": subscription if subscription and len(subscription) <= MAX_ID else "",
        "set_default": set_default,
    }


def parse_default(request, language: str) -> str:
    data = body(request)
    raw = data.get("payment_method_id", data.get("payment_method"))
    if raw in (None, ""):
        raise InputError(_say("The payment method id field is required when payment method is not present.", language))
    return card_id(raw, language)
