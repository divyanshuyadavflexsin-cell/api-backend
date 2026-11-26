"""Changing customers.

A changed email is not saved here: the form is saved, then a code is sent to the new address (`customer_email`)."""

from django.db import transaction
from django.utils import timezone

from apps.locations.models import Address, State

from . import customer_email
from .customer_scopes import customers_visible_to
from .models import User
from .people import PersonError, sign_out


def _customer(actor, country_id: int, customer_id: int) -> User:
    customer = customers_visible_to(actor, country_id).filter(pk=customer_id).select_for_update().first()
    if customer is None:
        raise PersonError("User not found")
    return customer


@transaction.atomic
def update_customer(*, actor, country_id: int, customer_id: int, data: dict) -> tuple[User, bool]:
    """Saves the form. Returns the customer and whether a new email still has to be confirmed with a code."""
    customer = _customer(actor, country_id, customer_id)
    now = timezone.now()
    customer.first_name, customer.last_name = data["first_name"], data["last_name"]
    customer.gender, customer.dob = data["gender"] or None, data["dob"]
    customer.calling_code, customer.mobile = data["calling_code"] or None, data["mobile"]
    customer.status, customer.updated_at = (1 if data["active"] else 0), now
    if data["image_name"]:
        customer.image_name, customer.dir_name = data["image_name"], data["dir_name"] or None
    customer.save()
    if not data["active"]:
        sign_out(customer)
    _write_address(customer, data["address"], f"{data['first_name']} {data['last_name']}", now)
    new_email = customer_email.is_change(customer, data["email"])
    if new_email:
        customer_email.check_available(customer, data["email"])  # refused before anything above is saved
    return customer, new_email


def _write_address(customer: User, a: dict, full_name: str, now) -> None:
    """Only what was filled in is written, onto the default address (every language's copy of it)."""
    values = {k: v for k, v in a.items() if v not in ("", None)}
    if not values:
        return
    if "state_id" in values:
        state = State.objects.filter(pk=values["state_id"]).first()
        if state is None:
            raise PersonError("The state is not valid.")
        values["state_name"] = state.name[:30]
    rows = Address.objects.filter(user=customer, is_deleted=False)
    default = rows.filter(is_default=True) or rows.order_by("-id")[:1]
    ids = [r.pk for r in default]
    if ids:
        Address.objects.filter(pk__in=ids).update(full_name=full_name, updated_at=now, **values)


@transaction.atomic
def set_status(*, actor, country_id: int, customer_id: int, active: bool) -> None:
    customer = _customer(actor, country_id, customer_id)
    customer.status, customer.updated_at = (1 if active else 0), timezone.now()
    customer.save(update_fields=["status", "updated_at"])
    if not active:
        sign_out(customer)


@transaction.atomic
def delete_customer(*, actor, country_id: int, customer_id: int) -> bool:
    try:
        customer = _customer(actor, country_id, customer_id)
    except PersonError:
        return False
    customer.is_deleted, customer.updated_at = True, timezone.now()
    customer.save(update_fields=["is_deleted", "updated_at"])
    sign_out(customer)
    return True
