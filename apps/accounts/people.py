"""What staff members and sub admins have in common.

The two languages their names are kept in, the check that a role may be handed out by the person giving it, ending a
person's sessions, and (in `staff_mail.py`) the mail that invites them to choose a password."""

from django.utils import timezone

from apps.authn.models import AccessToken
from apps.locations.models import Language

from .role_selectors import role_queryset

LANGUAGES = ("en", "es")  # every name is stored in both


class PersonError(ValueError):
    """A refusal with a message that is safe to show."""


def languages() -> dict[str, Language]:
    found = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    if len(found) < len(LANGUAGES):
        raise PersonError("The languages are not set up.")
    return found


def check_role(actor, country_id: int, role_id: int | None) -> None:
    """A role may only be given if the person giving it could see it (their own roles): nobody hands out more than
    they have."""
    if role_id is not None and not role_queryset(user=actor, country_id=country_id).filter(pk=role_id).exists():
        raise PersonError("The selected role is not valid.")


def sign_out(user) -> None:
    AccessToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())


def role_id_of(person) -> int | None:
    """The role id kept on a staff or sub admin row. Old rows hold it as text, sometimes a list: take the first."""
    first = (person.employee_position or "").split(",")[0].strip()
    return int(first) if first.isdigit() else None
