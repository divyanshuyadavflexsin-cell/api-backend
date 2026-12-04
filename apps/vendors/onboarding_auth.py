# ruff: noqa: E501
"""Who may fill in, read or change a vendor application (storefront Phase 6).

Laravel trusted a `user_id` (or an e-mail address) written in the request body. Anyone could therefore read another
applicant's bank account, identity papers and tax numbers (`vendor-signup-details`, `get-documents`), delete their
papers (`delete-document`), upload papers into their file, and overwrite their details. `vendor-signup-*-web` also did
`updateOrCreate` on the e-mail address: posting somebody's address with a new password changed THEIR password and made
the account a vendor, an administrator's included.

Here an application is touched only with one of three proofs, and the `user_id` in a request is only ever a cross-check:

1. the access token (`Authorization: Bearer ...`) of the vendor themselves, or
2. the sign-up token (`X-Onboarding-Token`), handed out when the application is started with the right password. It is
   signed, expires (ONBOARDING_TOKEN_HOURS) and stops working when the password changes, or
3. the one-time "correct your application" link an administrator mailed (`X-Profile-Edit-Token` + `user_id`), which only
   works while the administrator's edit window (`prfl_edit_tkn_sts`) is open.

Changing is a second question: a submitted application is locked until an administrator asks for more information.
"""

import hashlib
import hmac

from django.conf import settings
from django.core import signing
from rest_framework.exceptions import NotAuthenticated, PermissionDenied

from apps.accounts.models import User
from apps.accounts.people import PersonError
from apps.common.storefront import ascii_int, body
from apps.vendors.models import UserDocument

# Naming: a vendor is a "vendor" everywhere, including `users.user_type` (the legacy database said "supplier": migration
# accounts.0003 and the legacy importer convert it).
SALT = "vendor-onboarding"
TOKEN_HEADER = "HTTP_X_ONBOARDING_TOKEN"  # noqa: S105 (a header name, not a secret)
EDIT_HEADER = "HTTP_X_PROFILE_EDIT_TOKEN"
DRAFT = "0"  # users.vendor_application_status: 0 being filled in, 1 submitted

LOCKED = "Your application has been submitted and cannot be changed right now."
NOT_ACTIVE = "Your account is not active. Please contact support."


class OnboardingError(PersonError):
    """A refusal with a message that is safe to show."""


def _fingerprint(user: User) -> str:
    return hashlib.sha256((user.password or "").encode()).hexdigest()[:16]


def issue_token(user: User) -> str:
    """The sign-up token of an application. Tied to the password: a password change ends it."""
    return signing.dumps({"uid": user.pk, "fp": _fingerprint(user)}, salt=SALT)


def _user_of_token(raw: str) -> User | None:
    try:
        claims = signing.loads(raw, salt=SALT, max_age=settings.ONBOARDING_TOKEN_HOURS * 3600)
        user = User.objects.filter(pk=int(claims["uid"]), is_deleted=False).first()
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None
    if user is None or not hmac.compare_digest(claims.get("fp", ""), _fingerprint(user)):
        return None
    return user


def _user_of_edit_link(request) -> User | None:
    raw = request.META.get(EDIT_HEADER, "")
    claimed = ascii_int(body(request).get("user_id", request.query_params.get("user_id")))
    if not raw or claimed is None:
        return None
    user = User.objects.filter(pk=claimed, is_deleted=False).first()
    if user is None or not user.prfl_edit_tkn or not user.prfl_edit_tkn_sts:
        return None
    return user if hmac.compare_digest(user.prfl_edit_tkn.encode(), raw.encode()) else None


def applicant(request) -> User:
    """The vendor applicant this request is about, proven by one of the three credentials. Raises 401 / 403 otherwise."""
    user = getattr(request, "user", None)
    found = user if user is not None and user.is_authenticated else None
    if found is None and request.META.get(TOKEN_HEADER):
        found = _user_of_token(request.META[TOKEN_HEADER])
    if found is None:
        found = _user_of_edit_link(request)
    if found is None:
        raise NotAuthenticated
    if found.user_type != "vendor" or found.is_deleted:
        raise PermissionDenied
    claimed = body(request).get("user_id", request.query_params.get("user_id"))
    if claimed not in (None, "") and ascii_int(claimed) != found.pk:
        raise PermissionDenied  # somebody else's id next to my credential: a mix-up or an attack, never served
    return found


def form_applicant(request, *, document_id=None) -> User:
    """The applicant of a call of the storefront sign-up form, which stays OPEN as in Laravel (the business decided so):
    no login is needed and any login token is ignored. The vendor is found by the sign-up token if one is sent, else by
    `user_id`, else by `email` or by the owner of `document_id`. Changing still obeys `ensure_editable`."""
    found = _user_of_token(request.META[TOKEN_HEADER]) if request.META.get(TOKEN_HEADER) else None
    data = body(request)
    if found is None:
        claimed = ascii_int(data.get("user_id", request.query_params.get("user_id")))
        if claimed:
            found = User.objects.filter(pk=claimed, is_deleted=False).first()
    if found is None and isinstance(data.get("email"), str) and data["email"].strip():
        found = User.objects.filter(email__iexact=data["email"].strip(), is_deleted=False).first()
    if found is None and document_id not in (None, ""):
        owner = ascii_int(document_id)
        row = UserDocument.objects.filter(pk=owner, is_deleted=False).first() if owner else None
        found = row.user if row is not None and not row.user.is_deleted else None
    if found is None:
        raise NotAuthenticated
    if found.user_type != "vendor":
        raise PermissionDenied
    return found


def ensure_editable(user: User) -> None:
    """A draft can be changed; a submitted application only while an administrator's edit window is open."""
    if user.status in (0, 3):
        raise OnboardingError(NOT_ACTIVE)  # blocked or refused by an administrator
    if user.vendor_application_status != DRAFT and not user.prfl_edit_tkn_sts:
        raise OnboardingError(LOCKED)
