"""The response conventions of the legacy Laravel API, in one place (task B4).

The admin was built against these shapes, so they are kept:
- success:        {"status": true, ..., "code": 200}
- business error: {"status": false, "message": "...", "code": 200}   (HTTP 200, Laravel did that)
- list:           {"status": true, "records": [...], "paginate": [{"total_records": n, ...}], "code": 200}
"""

import logging
from dataclasses import dataclass

from django.core.exceptions import RequestDataTooBig
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


def ok(message: str | None = None, **data) -> Response:
    body = {"status": True, **({"message": message} if message else {}), **data, "code": 200}
    return Response(body)


def fail(message: str, code: int = 200, http_status: int | None = None) -> Response:
    """A refused request. Laravel answered HTTP 200 with status:false, so that is the default."""
    return Response({"status": False, "message": message, "code": code}, status=http_status or status.HTTP_200_OK)


def first_error(detail) -> str:
    """The first validation message, as Laravel's `$validator->errors()->first()`."""
    if isinstance(detail, dict):
        detail = next(iter(detail.values()), "")
    if isinstance(detail, list | tuple):
        detail = detail[0] if detail else ""
    return first_error(detail) if isinstance(detail, dict | list | tuple) else str(detail)


def exception_handler(exc, context):
    """Same error body for every failure. Never includes exception text (Laravel returned it in 87 places)."""
    if isinstance(exc, exceptions.ValidationError):
        return fail(first_error(exc.detail))
    if isinstance(exc, exceptions.NotAuthenticated | exceptions.AuthenticationFailed):
        return Response({"message": "Unauthenticated."}, status=status.HTTP_401_UNAUTHORIZED)  # Laravel's 401 body
    if isinstance(exc, RecursionError) and "decoding a JSON" in str(exc):
        return fail("The request is not valid.", code=400, http_status=400)  # a body nested thousands of levels deep
    if isinstance(exc, RequestDataTooBig):
        return fail("The request is too large.", code=413, http_status=413)
    if isinstance(exc, exceptions.PermissionDenied):
        return fail("You do not have permission to do this.", code=403, http_status=403)
    if isinstance(exc, Http404 | exceptions.NotFound):
        return fail("Not found.", code=404, http_status=404)
    response = drf_exception_handler(exc, context)
    if response is not None:  # other DRF errors (405, 415, throttled ...)
        message = "Too many attempts. Please try again later." if response.status_code == 429 else "Request failed."
        return fail(message, code=response.status_code, http_status=response.status_code)
    logger.exception("Unhandled error in %s", context.get("view"))
    return fail("Something went wrong", code=500, http_status=500)


@dataclass(frozen=True)
class ListParams:
    """The list protocol of every admin list (see the Next.js list kit)."""

    page: int
    per_page: int
    keyword: str
    order_by: str
    descending: bool
    alphabet: str = ""  # "A".. "Z": names starting with it; "All" or empty means no filter

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page

    @classmethod
    def from_request(cls, request, *, default_order: str = "id", default_desc: bool = True) -> "ListParams":
        q = request.query_params

        def number(name: str, default: int) -> int:
            try:
                return max(1, int(q.get(name) or default))
            except (TypeError, ValueError):
                return default

        per_page = number("per_page", 10)
        keyword = " ".join(q.get("keyword", "").split())  # a pasted tab or a doubled space must not hide every row
        letter = q.get("alphabetic_search", "")
        letter = "" if letter == "All" else letter
        if q.get("is_limit") == "0":  # "give me everything" (dropdowns): one big page
            return cls(1, 1000, keyword, q.get("orderby") or default_order, default_desc, letter)
        order_to = (q.get("orderto") or "").lower()
        return cls(
            page=number("page", 1),
            per_page=per_page,
            keyword=keyword,
            order_by=q.get("orderby") or default_order,
            descending=default_desc if order_to not in ("asc", "desc") else order_to == "desc",
            alphabet=letter,
        )


def list_response(records: list, total: int) -> Response:
    return Response(
        {
            "status": True,
            "records": records,
            "paginate": [{"total_records": total, "current_page_records": len(records)}],
            "code": 200,
        }
    )


def country_id_from(request) -> int:
    """The admin sends the selected country in the `country-id` header. Default 1 (India), as Laravel."""
    value = request.headers.get("country-id", "")
    return int(value) if value.isdigit() else 1


def language_id_from(request) -> int:
    from apps.locations.models import Language

    code = request.query_params.get("language_code") or request.data.get("language_code") or "en"
    language = Language.objects.filter(language_code=code).only("id").first()
    return language.id if language else 1  # 1 is English


def laravel_datetime(value) -> str | None:
    """Laravel 5.8 serialised timestamps as 'Y-m-d H:i:s' (UTC), not ISO 8601."""
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None
