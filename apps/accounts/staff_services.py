"""Creating, changing and deleting staff members.

Laravel looked up the person to change or delete by their user id alone: any signed-in user could edit or delete ANY
user (a vendor, an admin) by sending that id to the staff calls. Here the person must be a staff member the user may
see. A draft that was saved again also gave the person a new password, and finishing a draft never sent the mail."""

from django.db import transaction
from django.utils import timezone

from apps.catalog.product_scopes import stores_visible_to
from apps.catalog.translation import Translator, get_translator, safe_translate
from apps.vendors.models import StoreStaff

from .models import StaffMember, User
from .people import PersonError, check_role, languages, sign_out
from .staff_mail import send_invitation
from .staff_scopes import staff_users_visible_to


class StaffError(PersonError):
    """A refusal with a message that is safe to show."""


def _set_stores(user, country_id: int, staff_user, store_ids: list[int]) -> None:
    allowed = set(stores_visible_to(user).filter(country_id=country_id, pk__in=store_ids).values_list("pk", flat=True))
    if set(store_ids) - allowed:
        raise StaffError("One of the stores is not valid.")
    StoreStaff.objects.filter(user=staff_user).exclude(store_id__in=store_ids).delete()
    for store_id in store_ids:
        StoreStaff.objects.get_or_create(user=staff_user, store_id=store_id)


def _write_members(actor, staff_user, country_id: int, d: dict, translator: Translator, *, creating: bool) -> None:
    now = timezone.now()
    for code, language in languages().items():

        def tr(text: str, code=code) -> str:
            return safe_translate(text, d["from_language"], code, translator) if text else text

        values = {
            "country_id": country_id,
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
            "status": d["status"],
            "is_deleted": False,
            "updated_at": now,
        }
        if creating:
            StaffMember.objects.update_or_create(
                user=staff_user,
                language=language,
                defaults={**values, "created_by": actor.pk, "created_at": now},
            )
        else:
            StaffMember.objects.filter(user=staff_user, language=language).update(**values)


@transaction.atomic
def save_staff(
    *,
    actor,
    country_id: int,
    data: dict,
    staff_user_id: int | None = None,
    draft: bool = False,
    translator: Translator | None = None,
) -> tuple[User, bool]:
    """Create a staff member, or change one the actor may see. Returns the person and whether to send the invitation.

    A draft has no role or name required and is switched off. Whoever finishes it is sent the invitation (once: only
    while the person has not chosen a password yet)."""
    translator = translator or get_translator()
    now = timezone.now()
    status = bool(data["active"]) and not draft
    data = {**data, "status": status}

    if staff_user_id is None:
        check_role(actor, country_id, data["employee_position"])
        if User.objects.filter(email__iexact=data["email"]).exists():
            raise StaffError("The email has already been taken.")
        staff = User(
            email=data["email"],
            user_type="staff",
            country_id=country_id,
            role=data["employee_position"],
            status=1 if status else 0,
            created_at=now,
            updated_at=now,
        )
        staff.set_unusable_password()  # nobody knows a password: the person chooses one from the mail
        staff.save()
        _write_members(actor, staff, country_id, data, translator, creating=True)
        invite = status
    else:
        staff = staff_users_visible_to(actor, country_id).filter(pk=staff_user_id).select_for_update().first()
        if staff is None:
            raise StaffError("Staff member not found")
        check_role(actor, country_id, data["employee_position"])
        if data["email"] != staff.email.lower():
            raise StaffError("The email of a staff member cannot be changed.")
        was_active = StaffMember.objects.filter(user=staff, status=True).exists()
        if draft:  # saving a draft again must not switch off someone who is already working
            data["status"] = was_active
        staff.role = data["employee_position"] or staff.role
        staff.status, staff.updated_at = (1 if data["status"] else 0), now
        staff.save(update_fields=["role", "status", "updated_at"])
        _write_members(actor, staff, country_id, data, translator, creating=False)
        if not data["status"]:
            sign_out(staff)  # switched off: they are out at once, not when the token ends
        invite = bool(data["status"]) and not was_active and not staff.has_usable_password()
    _set_stores(actor, country_id, staff, data["store_ids"])
    return staff, invite


def invite(staff: User, language: str = "en") -> None:
    member = StaffMember.objects.filter(user=staff).order_by("id").first()
    name = f"{member.first_name or ''}".strip() if member else ""
    send_invitation(email=staff.email, name=name, language=language, account="staff")


@transaction.atomic
def delete_staff(*, actor, country_id: int, staff_user_id: int) -> bool:
    """Remove a staff member (soft delete). Only staff the actor may see; never any other kind of user."""
    staff = staff_users_visible_to(actor, country_id).filter(pk=staff_user_id).select_for_update().first()
    if staff is None:
        return False
    staff.is_deleted, staff.updated_at = True, timezone.now()
    staff.save(update_fields=["is_deleted", "updated_at"])
    StaffMember.objects.filter(user=staff).update(is_deleted=True)
    StoreStaff.objects.filter(user=staff).delete()
    sign_out(staff)
    return True
