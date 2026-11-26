"""Creating, changing and deleting sub admins.

Laravel `update_subadmin` changed the email of ANY user by the id it was given (and reset the password when the row was
a draft), and `subadmin/delete` removed any sub admin without ending their session. New sub admins were mailed a six
digit `rand()` password. Here the person must be a sub admin the user may see, nobody gets a password, and a switched
off or deleted sub admin is signed out at once."""

from django.db import transaction
from django.utils import timezone

from apps.catalog.translation import Translator, get_translator, safe_translate

from .models import Subadmin, User
from .people import PersonError, check_role, languages, sign_out
from .staff_mail import send_invitation
from .subadmin_scopes import subadmin_users_visible_to


def _write_rows(actor, person: User, d: dict, translator: Translator, *, creating: bool) -> None:
    now = timezone.now()
    for code, language in languages().items():

        def tr(text: str, code=code) -> str:
            return safe_translate(text, d["from_language"], code, translator) if text else text

        values = {
            "first_name": tr(d["first_name"]),
            "last_name": tr(d["last_name"]),
            "image_name": d["image_name"] or None,
            "dir_name": d["dir_name"] or None,
            "calling_code": d["calling_code"] or None,
            "mobile": d["mobile"] or None,
            "employee_position": str(d["employee_position"]) if d["employee_position"] else None,
            "employee_position_name": d["employee_position_name"] or None,
            "dob": d["dob"],
            "gender": d["gender"] or None,
            "ID_number": d["id_number"] or None,
            "ID_type": d["id_type"] or None,
            "country": d["country"] or None,
            "state": d["state"] or None,
            "city": tr(d["city"]) or None,
            "township": tr(d["township"]) or None,
            "neighborhood": tr(d["neighborhood"]) or None,
            "address_1": tr(d["address_1"]) or None,
            "address_2": tr(d["address_2"]) or None,
            "subadmin_status": d["finished"],
            "is_deleted": False,
            "updated_at": now,
        }
        if creating:
            Subadmin.objects.update_or_create(
                user=person, language=language, defaults={**values, "created_by": actor.pk, "created_at": now}
            )
        else:
            Subadmin.objects.filter(user=person, language=language).update(**values)


@transaction.atomic
def save_subadmin(
    *,
    actor,
    country_id: int,
    data: dict,
    user_id: int | None = None,
    draft: bool = False,
    translator: Translator | None = None,
) -> tuple[User, bool]:
    """Create a sub admin, or change one the actor may see. Returns the person and whether to send the invitation
    (when a sub admin is finished and switched on, once: only while they have not chosen a password)."""
    translator = translator or get_translator()
    now = timezone.now()
    data = {**data, "finished": not draft}

    if user_id is None:
        check_role(actor, country_id, data["employee_position"])
        if User.objects.filter(email__iexact=data["email"]).exists():
            raise PersonError("The email has already been taken.")
        person = User(
            email=data["email"],
            user_type="sub_admin",
            country_id=country_id,
            role=data["employee_position"],
            status=1 if data["active"] else 0,
            created_at=now,
            updated_at=now,
        )
        person.set_unusable_password()  # nobody knows a password: the person chooses one from the mail
        person.save()
        _write_rows(actor, person, data, translator, creating=True)
        return person, bool(data["finished"] and data["active"])

    person = subadmin_users_visible_to(actor, country_id).filter(pk=user_id).select_for_update().first()
    if person is None:
        raise PersonError("Sub admin not found")
    check_role(actor, country_id, data["employee_position"])
    if data["email"] != person.email.lower():
        raise PersonError("The email of a sub admin cannot be changed.")
    was_finished = Subadmin.objects.filter(user=person, subadmin_status=True).exists()
    if draft and was_finished:
        data["finished"] = True  # a draft saved on a finished sub admin does not take them back to a draft
    person.role = data["employee_position"] or person.role
    person.status, person.updated_at = (1 if data["active"] else 0), now
    person.save(update_fields=["role", "status", "updated_at"])
    _write_rows(actor, person, data, translator, creating=False)
    if not data["active"]:
        sign_out(person)
    send = bool(data["finished"] and data["active"] and not was_finished and not person.has_usable_password())
    return person, send


def invite(person: User, language: str = "en") -> None:
    row = Subadmin.objects.filter(user=person).order_by("id").first()
    send_invitation(
        email=person.email, name=(row.first_name or "").strip() if row else "", language=language, account="sub admin"
    )


@transaction.atomic
def delete_subadmin(*, actor, country_id: int, user_id: int) -> bool:
    person = subadmin_users_visible_to(actor, country_id).filter(pk=user_id).select_for_update().first()
    if person is None:
        return False
    person.is_deleted, person.updated_at = True, timezone.now()
    person.save(update_fields=["is_deleted", "updated_at"])
    Subadmin.objects.filter(user=person).update(is_deleted=True)
    sign_out(person)
    return True
