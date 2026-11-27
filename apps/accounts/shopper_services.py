# ruff: noqa: E501
"""The shopper's account: sign up, sign in, activate, profile and profile picture (storefront Phase 2).

Laravel sources: `ApiController@user_signup`, `user_login`, `verify_otp` (the activation half), and `UserController@
my_profile` / `edit_profile`. What changed, and why, is written next to each function.
"""

import logging
import re
from datetime import datetime, timezone

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone as dj_timezone
from user_agents import parse as parse_user_agent

from apps.authn import password_reset
from apps.authn.tokens import issue_token
from apps.common.attempts import bump, count
from apps.common.files import profile_image_url
from apps.common.storefront import clean_text
from apps.locations.models import Country
from apps.shopping.guest_merge import merge_guest_shopping
from apps.shopping.models import ShoppingList
from apps.uploads.storage import UploadError, save_image

from .models import User, UserAgentInfo, UserDevice
from .people import PersonError

logger = logging.getLogger(__name__)

BAD_LOGIN = "The username or password is incorrect. Please try again."
NOT_ACTIVE = "Account isn't active. Please contact user support."
EMAIL_TAKEN = "The email has already been taken."
TOO_MANY_LOGINS = "Too many attempts. Please try again later."
MAX_LOGIN_FAILURES = 10  # per account AND address in LOGIN_LOCK_MINUTES (on top of the per-address throttle)
MAX_LOGIN_FAILURES_ANYWHERE = 60  # per account from all addresses together: the guard against a spread-out guesser
LOGIN_LOCK_MINUTES = 15
PRIMARY_LIST_NAME = "Pantheia List"
_AVATAR_NAME = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


class AccountError(PersonError):
    """A refusal with a message that is safe to show (the key of a message in `common.messages`)."""


def _now():
    return dj_timezone.now()


# ---- sign up and activation -------------------------------------------------------------------------------------


def sign_up(parsed: dict, *, country_id: int, language_id: int, language: str) -> User:
    """Creates an inactive customer with their primary list, and sends the confirmation code by e-mail (and SMS).

    The account stays inactive (`status` 0) until the code is confirmed with `verify_otp`."""
    now = _now()
    if not Country.objects.filter(pk=country_id, is_deleted=False).exists():
        raise AccountError("The selected country id is invalid.")
    try:
        with transaction.atomic():
            if User.objects.filter(email__iexact=parsed["email"]).exists():
                raise AccountError(EMAIL_TAKEN)
            user = User.objects.create_user(
                parsed["email"],
                parsed["password"],
                first_name=parsed["first_name"],
                last_name=parsed["last_name"],
                mobile=parsed["mobile"],
                calling_code=parsed["calling_code"],
                gender=parsed["gender"],
                dob=parsed["dob"],
                user_type="user",
                status=0,
                country_id=country_id,
                created_at=now,
                updated_at=now,
            )
            ShoppingList.objects.create(
                user=user,
                country_id=country_id,
                language_id=language_id,
                name=PRIMARY_LIST_NAME,
                is_primary=1,
                created_at=now,
                updated_at=now,
            )
    except IntegrityError:  # two sign-ups with the same address at the same moment
        raise AccountError(EMAIL_TAKEN) from None
    # The code goes to the e-mail address ONLY. Laravel also texted it to the number typed in the form: whoever signed up
    # with a victim's address and their own phone received the code, "proved" an address they do not own, and took the
    # victim's identity on the site.
    password_reset.request_code(user.email, language, purpose="signup")
    return user


def activate_if_pending(user: User) -> None:
    """After the code is confirmed: a customer who never activated their account becomes active.

    Laravel set `status = 1` for ANY non-vendor who passed `verify_otp`, so an account an administrator had blocked
    could switch itself back on through "forgot password". Only an account that was never activated is activated."""
    if user.user_type != "user" or user.is_account_activate:
        return  # customers only: never a vendor, staff or administrator draft
    User.objects.filter(pk=user.pk, user_type="user", is_account_activate=False).update(
        status=1, is_account_activate=True, updated_at=_now()
    )


# ---- sign in ----------------------------------------------------------------------------------------------------


def _client_ip(request) -> str:
    return request.META.get("REMOTE_ADDR", "")  # the address the web server saw (the proxy setting decides trust)


def _failures_key(email: str, ip: str | None = None) -> str:
    return f"shopper-login-failures:{email.lower()}:{ip}" if ip is not None else f"shopper-login-total:{email.lower()}"


def check_credentials(email: str, password: str, ip: str = "") -> User:
    """The customer behind the email and password. Raises with `BAD_LOGIN` for every wrong guess alike.

    The lock is per account AND address, so a stranger cannot lock a customer out by guessing wrong passwords from
    their own address; a guesser spread over many addresses meets the (much higher) per-account total."""
    local, total = _failures_key(email, ip or "-"), _failures_key(email)
    if count(local) >= MAX_LOGIN_FAILURES or count(total) >= MAX_LOGIN_FAILURES_ANYWHERE:
        raise AccountError(TOO_MANY_LOGINS)
    user = User.objects.filter(email__iexact=email, user_type="user").first()
    if user is None:
        make_password(password)  # spend the same time as a real check: the answer time must not tell "no such user"
        _count_failure(local, total)
        raise AccountError(BAD_LOGIN)
    if user.is_deleted or not user.check_password(password):
        _count_failure(local, total)
        raise AccountError(BAD_LOGIN)
    cache.delete(local)
    return user


def _count_failure(local: str, total: str) -> None:
    bump(local, LOGIN_LOCK_MINUTES * 60)
    bump(total, LOGIN_LOCK_MINUTES * 60)


def sign_in(user: User, request, data) -> tuple[str, datetime]:
    """Issues the access token, records the device and merges the guest cart and lists into the account.

    The device note and the guest merge are courtesies: when either fails the shopper is still signed in."""
    try:
        _note_device(user, request, data)
        merge_guest_shopping(data.get("unique_id"), user)
    except Exception:
        logger.exception("Sign-in side work failed for user %s; signing in anyway", user.pk)
    token, expires_at = issue_token(user)
    user.last_login = datetime.now(timezone.utc)
    user.save(update_fields=["last_login"])
    return token, expires_at


def _note_device(user: User, request, data) -> None:
    agent = parse_user_agent(request.headers.get("user-agent", ""))
    fields = {
        "ip_address": _client_ip(request),
        "device": agent.device.family,
        "browser": agent.browser.family,
        "operating_system": agent.os.family,
        "login": True,
    }
    row = UserAgentInfo.objects.filter(user_email=user.email).order_by("id").first()  # old data may hold duplicates
    if row is None:
        UserAgentInfo.objects.create(user_email=user.email, **fields)
    else:
        UserAgentInfo.objects.filter(pk=row.pk).update(**fields)
    device_type, device_token = clean_text(data.get("device_type")), clean_text(data.get("device_token"))
    if isinstance(device_type, str) and isinstance(device_token, str) and device_type and device_token:
        device = UserDevice.objects.filter(user=user).order_by("id").first()
        values = {"device_type": device_type[:255], "device_token": device_token[:4096]}
        if device is None:
            UserDevice.objects.create(user=user, **values)
        else:
            UserDevice.objects.filter(pk=device.pk).update(**values)


def login_payload(user: User, token: str, expires_at: datetime) -> dict:
    return {
        "status": True,
        "user_id": user.pk,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "country_id": user.country_id,
        "user_type": user.user_type,
        "is_account_activate": "1" if user.is_account_activate else "0",
        "access_token": token,
        "token_type": "Bearer",
        "expires_at": expires_at.strftime("%Y-%m-%d %H:%M:%S"),
        "code": 200,
    }


# ---- profile ----------------------------------------------------------------------------------------------------


def avatar_url(user: User) -> str:
    if not user.image_name:
        return f"{settings.PUBLIC_FILES_BASE_URL.rstrip('/')}/images/default-user-icon.jpg"
    return profile_image_url(user.image_name, user.dir_name) or ""


def profile_record(user: User) -> dict:
    return {
        "id": user.pk,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "full_name": f"{user.first_name or ''} {user.last_name or ''}".strip(),
        "gender": user.gender,
        "email": user.email,
        "calling_code": user.calling_code,
        "mobile": user.mobile,
        "dob": user.dob.isoformat() if user.dob else None,
        "image_name": user.image_name,
        "dir_name": user.dir_name,
        "profile_image": avatar_url(user),
    }


def own_picture(reference) -> tuple[str, str] | None:
    """(image_name, dir_name) of a picture THIS server stored, from the value the page sends back after uploading.

    Laravel accepted any text there and rendered it later (`javascript:` and tracking-pixel URLs included). Only the
    pictures in our own uploads folder are accepted, by URL on this server or by `uploads/<name>`."""
    text = str(reference or "").strip()
    if not text:
        return None
    base = settings.PUBLIC_FILES_BASE_URL.rstrip("/")
    prefixes = (
        f"{base}/images/{settings.UPLOAD_DIR_NAME}/",
        f"images/{settings.UPLOAD_DIR_NAME}/",
        f"{settings.UPLOAD_DIR_NAME}/",
    )
    for prefix in prefixes:
        if text.startswith(prefix):
            name = text[len(prefix) :]
            return (name, settings.UPLOAD_DIR_NAME) if _AVATAR_NAME.fullmatch(name) and ".." not in name else None
    return None


def save_picture(upload) -> dict:
    """Stores an uploaded picture for a profile (checked as a real image, never under the client's file name)."""
    try:
        return save_image(upload)
    except UploadError as error:
        raise AccountError(str(error)) from None


def update_profile(user: User, parsed: dict, picture: tuple[str, str] | None) -> User:
    """Names always; birthday and gender only when sent (Laravel overwrote them with null when the form left them out)."""
    user.first_name, user.last_name = parsed["first_name"], parsed["last_name"]
    if parsed["dob"] is not None:
        user.dob = parsed["dob"]
    if parsed["gender"]:
        user.gender = parsed["gender"]
    if picture is not None:
        user.image_name, user.dir_name = picture
    user.updated_at = _now()
    user.save(update_fields=["first_name", "last_name", "dob", "gender", "image_name", "dir_name", "updated_at"])
    return user


def set_picture(user: User, picture: tuple[str, str]) -> User:
    user.image_name, user.dir_name, user.updated_at = picture[0], picture[1], _now()
    user.save(update_fields=["image_name", "dir_name", "updated_at"])
    return user


def mail_profile_updated(user: User, language: str) -> None:
    """A notice that the profile changed. Failing to send it never undoes the change."""
    subject = "Profile Updated Successfully" if language == "en" else "Perfil actualizado con éxito"
    body = (
        f"Hello {user.first_name},\n\nYour profile was updated. If this was not you, contact support."
        if language == "en"
        else f"Hola {user.first_name},\n\nTu perfil fue actualizado. Si no fuiste tú, contacta con soporte."
    )
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])
    except Exception:
        logger.warning("Profile notice to user %s was not sent", user.pk)
