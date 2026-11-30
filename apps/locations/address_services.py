"""A shopper's delivery addresses (Laravel `AddressController`).

Every query is scoped to the signed-in user. Laravel looked addresses up by id alone in `DeleteAddress` (any user's
address could be deleted) and deleted the opening hours of an address before checking who owned it (`UpdateAddress`).
Here a foreign or unknown id is simply "not found".
"""

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.people import PersonError
from apps.common.api import laravel_datetime

from .models import Address, AddressAvailability, Country, State

MAX_ADDRESSES = 50  # per shopper: a form that loops must not fill the table


class AddressError(PersonError):
    """A refusal with a message that is safe to show."""


def _own(user, address_id) -> Address:
    found = None
    if str(address_id).isascii() and str(address_id).isdigit() and len(str(address_id)) <= 9:
        found = Address.objects.filter(pk=int(address_id), user=user, is_deleted=False).first()
    if found is None:
        raise AddressError("Address not found.")
    return found


def _clock(value):
    return value.strftime("%H:%M:%S") if value else None


def _availability(addresses: list[Address]) -> dict[int, list[dict]]:
    rows = AddressAvailability.objects.filter(address_id__in=[a.pk for a in addresses], is_deleted=False).order_by("id")
    out: dict[int, list[dict]] = {}
    for row in rows:
        out.setdefault(row.address_id, []).append(
            {
                "address_id": row.address_id,
                "day": row.day,
                "opening_time": _clock(row.opening_time),
                "closing_time": _clock(row.closing_time),
                "status": row.status in ("true", "1"),  # a boolean, as the old model accessor gave: "false" is truthy
            }
        )
    return out


def listing(user) -> list[dict]:
    """The shopper's addresses, the default first, each with its opening hours and the names of country and state."""
    addresses = list(Address.objects.filter(user=user, is_deleted=False).order_by("-is_default", "id"))
    hours = _availability(addresses)
    countries = dict(
        Country.objects.filter(pk__in={a.country_id for a in addresses if a.country_id}).values_list("pk", "name")
    )
    states = dict(State.objects.filter(pk__in={a.state_id for a in addresses if a.state_id}).values_list("pk", "name"))
    return [
        {
            "id": a.pk,
            "user_id": a.user_id,
            "country_id": a.country_id,
            "address": a.address,
            "address_1": a.address_1,
            "full_name": a.full_name,
            "landmark": a.landmark,
            "neighborhood": a.neighborhood,
            "city": a.city,
            "township": a.township,
            "state_id": a.state_id,
            "state_name": states.get(a.state_id, a.state_name),
            "zip_code": a.zip_code,
            "lat": a.lat,
            "lng": a.lng,
            "calling_code": a.calling_code,
            "mobile": a.mobile,
            "language_id": a.language_id,
            "is_default": 1 if a.is_default else 0,  # the app compares with the number 1
            "is_deleted": 0,
            "created_at": laravel_datetime(a.created_at),
            "updated_at": laravel_datetime(a.updated_at),
            "availablity": hours.get(a.pk, []),
            "country_name": countries.get(a.country_id),
        }
        for a in addresses
    ]


def _check_places(parsed: dict) -> None:
    if parsed["country_id"] and not Country.objects.filter(pk=parsed["country_id"], is_deleted=False).exists():
        raise AddressError("The selected country id is invalid.")
    if parsed["state_id"] and not State.objects.filter(pk=parsed["state_id"]).exists():
        raise AddressError("The selected state id is invalid.")


def _fields(parsed: dict, language_id: int) -> dict:
    return {
        "language_id": language_id,
        "country_id": parsed["country_id"],
        "full_name": parsed["full_name"],
        "landmark": parsed["landmark"],
        "address": parsed["address"],
        "address_1": parsed["address_1"],
        "neighborhood": parsed["neighborhood"],
        "city": parsed["city"],
        "township": parsed["township"],
        "state_id": parsed["state_id"],
        "state_name": parsed["state_name"],
        "zip_code": parsed["zip_code"],
        "lat": parsed["lat"],
        "lng": parsed["lng"],
        "calling_code": parsed["calling_code"],
        "mobile": parsed["mobile"],
    }


def _save_hours(address: Address, hours: list[dict], language_id: int, now) -> None:
    AddressAvailability.objects.filter(address=address).delete()
    AddressAvailability.objects.bulk_create(
        [
            AddressAvailability(address=address, language_id=language_id, created_at=now, updated_at=now, **row)
            for row in hours
        ]
    )


def create(user, parsed: dict, language_id: int) -> Address:
    _check_places(parsed)
    now = timezone.now()
    with transaction.atomic():
        User.objects.select_for_update().filter(
            pk=user.pk
        ).first()  # one create at a time per shopper: the cap and "first is default" hold
        count = Address.objects.filter(user=user, is_deleted=False).count()
        if count >= MAX_ADDRESSES:
            raise AddressError("You can save up to 50 addresses. Please delete one first.")
        address = Address.objects.create(
            user=user, is_default=count == 0, created_at=now, updated_at=now, **_fields(parsed, language_id)
        )
        _save_hours(address, parsed["availability"], language_id, now)
    return address


def update(user, address_id, parsed: dict, language_id: int) -> Address:
    _check_places(parsed)
    now = timezone.now()
    with transaction.atomic():
        address = _own(user, address_id)
        for field, value in _fields(parsed, language_id).items():
            setattr(address, field, value)
        address.updated_at = now
        address.save()
        _save_hours(address, parsed["availability"], language_id, now)
    return address


def delete(user, address_id) -> None:
    """Soft delete. When the default address goes, the oldest remaining one becomes the default."""
    with transaction.atomic():
        address = _own(user, address_id)
        was_default = address.is_default
        address.is_deleted, address.is_default, address.updated_at = True, False, timezone.now()
        address.save(update_fields=["is_deleted", "is_default", "updated_at"])
        if was_default:
            heir = Address.objects.filter(user=user, is_deleted=False).order_by("id").first()
            if heir is not None:
                Address.objects.filter(pk=heir.pk).update(is_default=True)


def make_default(user, address_id) -> None:
    """One default address. The id is checked FIRST: an unknown id used to leave the shopper with no default at all."""
    with transaction.atomic():
        address = _own(user, address_id)
        Address.objects.filter(user=user, is_deleted=False).exclude(pk=address.pk).update(is_default=False)
        Address.objects.filter(pk=address.pk).update(is_default=True, updated_at=timezone.now())
