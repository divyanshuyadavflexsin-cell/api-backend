"""Reading customers for the admin (Laravel `UserController@GetUsers`: one query per customer for the address, a total
that ignored the letter filter, and a catch that answered with the exception text)."""

from django.db.models import Q

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import profile_image_url
from apps.locations.models import Address

from .customer_scopes import customers_visible_to
from .models import User

SORT_COLUMNS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "email": "email",
    "gender": "gender",
    "status": "status",
    "createdon": "created_at",
    "created_at": "created_at",
    "srno": "id",
    "id": "id",
}


def list_customers(
    *, user, country_id: int, params: ListParams, customer_id: int | None = None, active: str = ""
) -> tuple[list[dict], int]:
    qs = customers_visible_to(user, country_id)
    if customer_id:
        qs = qs.filter(pk=customer_id)
    if active in ("0", "1"):
        qs = qs.filter(status=int(active))
    if params.alphabet:
        qs = qs.filter(first_name__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(
            Q(first_name__icontains=params.keyword)
            | Q(last_name__icontains=params.keyword)
            | Q(email__icontains=params.keyword)
            | Q(mobile__icontains=params.keyword)
        )
    total = qs.count()
    column = SORT_COLUMNS.get(params.order_by, "id")
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    addresses = _default_addresses([c.pk for c in page])
    return [_record(c, addresses.get(c.pk)) for c in page], total


def _default_addresses(user_ids: list[int]) -> dict[int, Address]:
    """Each customer's default address (else the newest one), read in one query."""
    found: dict[int, Address] = {}
    rows = Address.objects.filter(user_id__in=user_ids, is_deleted=False).select_related("country", "state")
    for row in rows.order_by("-is_default", "-id"):
        found.setdefault(row.user_id, row)
    return found


def _record(c: User, a: Address | None) -> dict:
    return {
        "id": c.pk,
        "user_id": c.pk,
        "first_name": c.first_name,
        "last_name": c.last_name,
        "email": c.email,
        "gender": c.gender,
        "dob": c.dob.isoformat() if c.dob else None,
        "calling_code": c.calling_code,
        "mobile": c.mobile,
        "image_name": c.image_name,
        "dir_name": c.dir_name,
        "image_url": profile_image_url(c.image_name, c.dir_name),
        "status": 1 if c.status else 0,
        "user_type": c.user_type,
        "created_at": laravel_datetime(c.created_at),
        "address": a.address if a else None,
        "address_1": a.address_1 if a else None,
        "landmark": a.landmark if a else None,
        "neighborhood": a.neighborhood if a else None,
        "city": a.city if a else None,
        "city_name": a.city if a else None,
        "township": a.township if a else None,
        "state_id": a.state_id if a else None,
        "state": (a.state.name if a.state_id else a.state_name) if a else None,
        "country_id": a.country_id if a else None,
        "country": a.country.name if a and a.country_id else None,
        "zip_code": a.zip_code if a else None,
    }
