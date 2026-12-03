"""Deciding on a vendor's application.

(Laravel `UserController@updateVendorStatus`, `requestMoreInfo` and `VendorApplicationCommentController`.)

Laravel took any status for any user id, set role 137 on every change (wiping a role an admin had given), and tried to
mail a decision that did not exist for "inactive" and "pending" (an undefined variable, after the change was saved).
Here the status is one of the four known ones, the person must be a vendor of the country, the default role (the admin's
"Vendor Administrator") goes only to an approved vendor with none, and only an approval or a refusal sends a mail."""

import secrets

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.people import PersonError, sign_out

from . import vendor_mail
from .models import VendorApplicationComment
from .vendor_scopes import vendors_visible_to

INACTIVE, PENDING, APPROVED, DISAPPROVED = 0, 1, 2, 3
# a vendor can sign in while pending or approved; the other two statuses end its session
CAN_SIGN_IN = (PENDING, APPROVED)
SECTIONS = ("0", "1", "2", "3")  # business, bank, tax, verification details
COMMENT_STATUSES = ("0", "1", "2", "3")  # 0 waiting to be sent, 1 sent to the vendor


def _vendor(actor, country_id: int, vendor_id) -> User:
    if not str(vendor_id).isdigit():
        raise PersonError("The id field is required.")
    vendor = vendors_visible_to(actor, country_id).filter(pk=int(vendor_id)).select_for_update().first()
    if vendor is None:
        raise PersonError("Vendor not found!")
    return vendor


def _grouped(vendor: User, status: str) -> dict[str, list[str]]:
    """The comments of the given status, by the section they are about."""
    rows = VendorApplicationComment.objects.filter(user=vendor, status=status).order_by("id")
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row.type, []).append(row.comment)
    return grouped


def _named(grouped: dict[str, list[str]], language: str) -> dict[str, list[str]]:
    return {vendor_mail.SECTIONS.get(k, {}).get(language, "Other"): v for k, v in grouped.items()}


def _default_role_id(vendor: User) -> int | None:
    """The id of the "Vendor Administrator" role of the vendor's country, or None while an admin has not made one.

    It is found by name among the roles an administrator made (a vendor or staff member cannot pass as one by naming
    a role the same), so it survives a fresh database where the ids differ."""
    admins = [str(pk) for pk in User.objects.filter(user_type="admin").values_list("pk", flat=True)]
    role = (
        Role.objects.filter(
            name__iexact=settings.VENDOR_DEFAULT_ROLE_NAME, country_id=vendor.country_id, guard_name__in=admins
        )
        .order_by("pk")
        .first()
    )
    return role.pk if role else None


@transaction.atomic
def set_status(*, actor, country_id: int, vendor_id, status, language: str = "en") -> tuple[User, str | None]:
    """Change the status of a vendor. Returns the vendor and the mail to send ("approved", "denied" or None)."""
    if str(status) not in ("0", "1", "2", "3"):
        raise PersonError("The status must be 0 (inactive), 1 (pending), 2 (approved) or 3 (disapproved).")
    status = int(status)
    vendor = _vendor(actor, country_id, vendor_id)
    if vendor.status == status:
        return vendor, None  # nothing changes, so nobody is mailed again
    vendor.status, vendor.updated_at = status, timezone.now()
    if status == APPROVED and vendor.role is None:
        vendor.role = _default_role_id(vendor)
    vendor.save(update_fields=["status", "role", "updated_at"])
    if status not in CAN_SIGN_IN:
        sign_out(vendor)
    mail = {APPROVED: "approved", DISAPPROVED: "denied"}.get(status)
    return vendor, mail


def send_decision(vendor: User, mail: str, language: str = "en") -> None:
    grouped = _named(_grouped(vendor, "1"), language if language in ("en", "es") else "en") if mail == "denied" else {}
    vendor_mail.send_application_mail(
        kind=mail, email=vendor.email, name=vendor.first_name or "", language=language, grouped=grouped
    )


@transaction.atomic
def request_more_info(*, actor, country_id: int, vendor_id, language: str = "en") -> User:
    """Mail the vendor the waiting comments and a link to correct the application. The comments become "sent"."""
    vendor = _vendor(actor, country_id, vendor_id)
    waiting = _grouped(vendor, "0")
    token = secrets.token_urlsafe(32)  # Laravel made it with Hash::make(id.email.time): slow, and guessable parts
    link = (
        f"{settings.STOREFRONT_URL.rstrip('/')}/vendor-signup/create/"
        f"?email={vendor.email}&user_id={vendor.pk}&tkn={token}"
    )
    vendor.prfl_edit_tkn, vendor.prfl_edit_tkn_sts, vendor.updated_at = token, True, timezone.now()
    vendor.save(update_fields=["prfl_edit_tkn", "prfl_edit_tkn_sts", "updated_at"])
    VendorApplicationComment.objects.filter(user=vendor, status="0").update(status="1", updated_at=timezone.now())
    lang = language if language in ("en", "es") else "en"
    vendor_mail.send_application_mail(
        kind="more",
        email=vendor.email,
        name=vendor.first_name or "",
        language=lang,
        grouped=_named(waiting, lang),
        link=link,
    )
    return vendor


def comments_of(*, actor, country_id: int, vendor_id) -> list[dict]:
    vendor = vendors_visible_to(actor, country_id).filter(pk=vendor_id).first()
    if vendor is None:
        raise PersonError("Vendor not found!")
    rows = VendorApplicationComment.objects.filter(user=vendor).order_by("id")
    return [
        {
            "id": c.pk,
            "user_id": c.user_id,
            "type": c.type,
            "comment": c.comment,
            "status": c.status,
            "comment_by": c.comment_by,
        }
        for c in rows
    ]


@transaction.atomic
def add_comment(*, actor, country_id: int, vendor_id, section, comment, status) -> VendorApplicationComment:
    vendor = _vendor(actor, country_id, vendor_id)
    text = (comment or "").strip()
    if str(section) not in SECTIONS:
        raise PersonError("The type is not valid.")
    if str(status) not in COMMENT_STATUSES:
        raise PersonError("The status is not valid.")
    if not text:
        raise PersonError("The comment field is required.")
    now = timezone.now()
    return VendorApplicationComment.objects.create(
        user=vendor,
        type=str(section),
        comment=text,
        status=str(status),
        comment_by=actor.pk,
        created_at=now,
        updated_at=now,
    )


@transaction.atomic
def set_comment_status(*, actor, country_id: int, comment_id, status) -> VendorApplicationComment:
    if not str(comment_id).isdigit():
        raise PersonError("The id field is required.")
    if str(status) not in COMMENT_STATUSES:
        raise PersonError("The status is not valid.")
    row = VendorApplicationComment.objects.filter(pk=int(comment_id)).select_related("user").first()
    if row is None or not vendors_visible_to(actor, country_id).filter(pk=row.user_id).exists():
        raise PersonError("Comment not found.")
    row.status, row.updated_at = str(status), timezone.now()
    row.save(update_fields=["status", "updated_at"])
    return row
