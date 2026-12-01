"""The recurrences a promo can repeat at (daily, weekly ... and any the admin adds): list, add, change and delete.

A promo code stores its recurrence by title and a recurring promo by id, so changing or deleting one that is in use
would break them. A rename follows into the promo codes, and a delete or a shorter length is refused while it is used.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.common.api import ListParams, laravel_datetime

from .models import PromoCode, Recurrence, RecurringPromo
from .recurring import ids_in
from .services import PromoError, number_field, text_field

SORTABLE = {"id": "id", "title": "title", "name": "title", "days": "days", "created_at": "created_at"}
NOT_FOUND = "Recurrence not found."


def _record(r: Recurrence) -> dict:
    return {"id": r.pk, "title": r.title, "days": r.days, "created_at": laravel_datetime(r.created_at)}


def list_recurrences(params: ListParams) -> tuple[list[dict], int]:
    qs = Recurrence.objects.all()
    if params.keyword:
        qs = qs.filter(Q(title__icontains=params.keyword))
    total = qs.count()
    column = SORTABLE.get(params.order_by, "id")
    rows = qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
        params.offset : params.offset + params.per_page
    ]
    return [_record(r) for r in rows], total


def _clean(data: dict, *, current: Recurrence | None = None) -> tuple[str, int]:
    title = text_field(data.get("title"), "title", required=True)
    if Recurrence.objects.filter(title__iexact=title).exclude(pk=current.pk if current else None).exists():
        raise PromoError("This title already exists.")
    days = number_field(data.get("days"), "days", minimum=1)
    if days is None:
        raise PromoError("The days field is required.")
    if days != days.to_integral_value() or days > 3650:
        raise PromoError("The days must be a whole number of at most 3650.")
    return title, int(days)


def create_recurrence(data: dict) -> dict:
    title, days = _clean(data)
    now = timezone.now()
    return _record(Recurrence.objects.create(title=title, days=days, created_at=now, updated_at=now))


@transaction.atomic
def update_recurrence(recurrence_id: int, data: dict) -> dict | None:
    current = Recurrence.objects.select_for_update().filter(pk=recurrence_id).first()
    if current is None:
        return None
    title, days = _clean(data, current=current)
    too_long = PromoCode.objects.filter(recurrence__iexact=current.title, recurring_days__gt=days).count()
    if too_long:
        raise PromoError(f"{too_long} promo code(s) use a window longer than {days} days. Change them first.")
    PromoCode.objects.filter(recurrence__iexact=current.title).update(recurrence=title)
    current.title, current.days, current.updated_at = title, days, timezone.now()
    current.save()
    return _record(current)


@transaction.atomic
def delete_recurrence(recurrence_id: int) -> bool | None:
    """True when deleted, None when it does not exist. Raises PromoError while a promo uses it."""
    current = Recurrence.objects.select_for_update().filter(pk=recurrence_id).first()
    if current is None:
        return None
    codes = PromoCode.objects.filter(recurrence__iexact=current.title).count()
    recurring = sum(1 for p in RecurringPromo.objects.all() if current.pk in ids_in(p.recurrence))
    if codes or recurring:
        raise PromoError(
            f"This recurrence is used by {codes} promo code(s) and {recurring} recurring promo(s), "
            "so it cannot be deleted."
        )
    current.delete()
    return True
