"""The person who collects an order in the store (Laravel `AddSelfPickupAddress` and `GetSelfPickupAddress`).

One record per shopper, saved again whenever the checkout form changes it. It holds the receiver's identification
number, so it is only ever read or written through the signed-in shopper's own id.

Not done here (belongs to the order work, Phase 4): when the details change, Laravel also re-mailed the pickup OTP of
open self-pickup orders to the new receiver. That mail is built with the order itself.
"""

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.people import PersonError
from apps.common.api import laravel_datetime
from apps.locations.models import Country

from .models import SelfPickup


def _clock(value):
    return value.strftime("%H:%M:%S") if value else None


def record(pickup: SelfPickup | None) -> dict | None:
    if pickup is None:
        return None
    return {
        "id": pickup.pk,
        "user_id": pickup.user_id,
        "language_id": pickup.language_id,
        "country_id": pickup.country_id,
        "receiver": pickup.receiver,
        "identification_no": pickup.identification_no,
        "receiver_email": pickup.receiver_email,
        "calling_code": pickup.calling_code,
        "phone_number": pickup.phone_number,
        "pickup_date": pickup.pickup_date.isoformat() if pickup.pickup_date else None,
        "pickup_to": _clock(pickup.pickup_to),
        "pickup_from": _clock(pickup.pickup_from),
        "created_at": laravel_datetime(pickup.created_at),
        "updated_at": laravel_datetime(pickup.updated_at),
    }


def mine(user) -> SelfPickup | None:
    return SelfPickup.objects.filter(user=user).order_by("id").first()


def save(user, parsed: dict, *, language_id: int, country_id: int) -> SelfPickup:
    if not Country.objects.filter(pk=country_id, is_deleted=False).exists():
        raise PersonError("The selected country id is invalid.")
    now = timezone.now()
    with transaction.atomic():
        User.objects.select_for_update().filter(pk=user.pk).first()  # two first saves cannot create two records
        pickup = mine(user)
        if pickup is None:
            pickup = SelfPickup(user=user, created_at=now)
        pickup.language_id, pickup.country_id, pickup.updated_at = language_id, country_id, now
        for field in (
            "receiver", "identification_no", "receiver_email", "pickup_date", "pickup_to", "pickup_from",
            "calling_code", "phone_number",
        ):  # fmt: skip
            setattr(pickup, field, parsed[field])
        pickup.save()
    return pickup
