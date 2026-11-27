"""Shared plumbing of the customer storefront endpoints (storefront migration, Phase 0).

The storefront is public by nature: anyone may browse. What this module adds on top of the admin plumbing:

- `PublicStorefrontView`: public, rate limited, and it recognises a signed-in shopper WITHOUT ever failing on a stale
  token (Angular sends its cookie token on every call; Laravel's public routes ignored it).
- Input readers that never raise on hostile input. Laravel pasted `lat`/`lng` straight into a SQL string
  (`radians(" . $lat . ")`): any visitor could run SQL on the public home page. Here every number is parsed first.
"""

import math
import re
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.authentication import OptionalBearerTokenAuthentication
from apps.authn.policy import PUBLIC

_ASCII_INT = re.compile(r"^[0-9]{1,9}$")
DEFAULT_LANGUAGE_ID = 1  # English
DEFAULT_COUNTRY_ID = 1  # India, as Laravel
MAX_NUMBER = Decimal(10**9)  # no price, discount or rating comes anywhere near this


class PublicStorefrontView(APIView):
    """A public read of the shop. `self.shopper` is the signed-in user, or None for a guest."""

    policy = PUBLIC
    authentication_classes = [OptionalBearerTokenAuthentication]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"

    @property
    def shopper(self):
        user = getattr(self.request, "user", None)
        return user if user is not None and user.is_authenticated and not user.is_deleted else None


# ---- reading the request ----------------------------------------------------------------------------------------


def body(request) -> Mapping:
    """The JSON / form body as a mapping. A JSON list or a bare string (hostile or just wrong) is an empty body."""
    data = request.data
    return data if isinstance(data, Mapping) else {}


def clean_text(raw):
    """Free text safe for the database driver: no NUL byte and no lone surrogate (both make psycopg raise = a 500)."""
    if not isinstance(raw, str):
        return raw
    return raw.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")


def value(request, name: str, default=None):
    """A request value from the body, else the query string (Laravel's `$request->name` reads both)."""
    data = body(request)
    if name in data and data[name] not in (None, ""):
        return clean_text(data[name])
    found = request.query_params.get(name)
    return clean_text(found) if found not in (None, "") else default


def ascii_int(raw) -> int | None:
    """A non-negative integer made of ASCII digits only. `"²".isdigit()` is True and `int("²")` raises: not here."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw <= 2_147_483_647 else None
    text = str(raw).strip() if raw is not None else ""
    return int(text) if _ASCII_INT.match(text) else None


def positive_int(raw, default: int, maximum: int) -> int:
    number = ascii_int(raw)
    if number is None or number < 1:
        return default
    return min(number, maximum)


def country_id(request, *, allow_body: bool = False) -> int:
    """The shopper's country: header `country-id` (the Angular interceptor), default 1."""
    if allow_body:
        wanted = ascii_int(value(request, "country_id"))
        if wanted:
            return wanted
    wanted = ascii_int(request.headers.get("country-id", ""))
    return wanted or DEFAULT_COUNTRY_ID


def language_id(request) -> int:
    from apps.locations.models import Language

    code = str(value(request, "language_code", "en"))[:10]
    found = Language.objects.filter(language_code=code).values_list("id", flat=True).first()
    return found or DEFAULT_LANGUAGE_ID


def coordinate(raw, *, limit: float) -> float | None:
    """A latitude (limit 90) or longitude (limit 180) as a float, or None when missing, not a number or out of range."""
    try:
        number = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and -limit <= number <= limit else None


def location(request) -> tuple[float | None, float | None]:
    return (
        coordinate(value(request, "lat"), limit=90.0),
        coordinate(value(request, "lng"), limit=180.0),
    )


def number_or_none(raw) -> Decimal | None:
    text = str(raw).strip()
    if len(text) > 40:  # no real price, discount or rating needs more digits; also keeps parsing cheap
        return None
    try:
        number = Decimal(text)
        # `int(Decimal("1e1000000"))` (what Django does for an integer column) takes minutes: bound every number.
        # `adjusted()` is the exponent of the leading digit, so it is checked before any arithmetic on the value.
        if not number.is_finite() or number.adjusted() > 9 or abs(number) > MAX_NUMBER:
            return None
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return None
    return number


def int_list(raw, *, limit: int = 100) -> list[int]:
    """`[1,2]`, `1,2`, `["1","2"]` or a real list: the store filter arrives in all of these shapes."""
    if raw in (None, ""):
        return []
    items = raw if isinstance(raw, list | tuple) else re.split(r"[\s,\[\]\"']+", str(raw))
    out: list[int] = []
    for item in items:
        number = ascii_int(item)
        if number is not None and number not in out:
            out.append(number)
        if len(out) >= limit:
            break
    return out


def direction(raw, default: str = "DESC") -> str:
    text = str(raw or "").upper()
    return text if text in ("ASC", "DESC") else default


def page_params(request, *, default_per_page: int = 10, max_per_page: int = 100) -> tuple[int, int, int]:
    """(page, per_page, offset). Laravel let a caller ask for `per_page=100000`: capped here."""
    per_page = positive_int(value(request, "per_page"), default_per_page, max_per_page)
    page = positive_int(value(request, "page"), 1, 100_000)
    return page, per_page, (page - 1) * per_page


# ---- writing the response ---------------------------------------------------------------------------------------


def money(raw) -> str:
    """PHP `number_format($x, 2, '.', '')`: "1234.50". Missing or unreadable numbers are "0.00"."""
    number = number_or_none(raw)
    if number is None:
        return "0.00"
    try:
        return str(number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except InvalidOperation:  # a number too large to hold cents ("1e400"): never a 500 on a public page
        return "0.00"
