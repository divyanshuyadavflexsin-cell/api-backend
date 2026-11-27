# ruff: noqa: E501
"""Proving a phone number with a code (Laravel `VendorController@send_otp`, `verify_mobile_otp` and the profile's
`send_otp_on_phone`).

The Laravel version let anyone, signed in or not, overwrite any account's pending number by sending its `user_id`,
stored the six digits in clear text, and `verify_mobile_otp` took only an `id` and a code: a caller could try the
million codes of every id and then replace the real mobile number of the account behind it. And it texted whatever
number it was given, without a limit. Here:

- a signed-in shopper acts on their OWN account only (`user_id` / `email` in the request are ignored);
- a caller without a login (vendor sign-up, before the account is active) may only act on an account that has never
  been activated and has no verified number yet;
- only a keyed hash of the code is stored, it lives 15 minutes, five wrong tries burn it;
- sending is limited per account and per number (see `notifications.sms`).
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.common.attempts import bump
from apps.notifications.sms import normalise, send_sms
from apps.vendors.models import UserBusinessDetail

from .models import User
from .people import PersonError

CODE_MINUTES = 15
MAX_WRONG_CODES = 5
MAX_SENDS_PER_HOUR = 5

SMS_TEXT = {
    "en": "Your OTP is: {code}. Please verify your phone number.",
    "es": "Tu OTP es: {code}. Verifica tu número de teléfono.",
}
MAIL_TEXT = {
    "en": (
        "OTP for verification",
        "Hello {name},\n\nYour verification code is {code}. It is valid for {minutes} minutes.",
    ),
    "es": (
        "OTP de verificación",
        "Hola {name},\n\nTu código de verificación es {code}. Es válido durante {minutes} minutos.",
    ),
}


class MobileOtpError(PersonError):
    """A refusal with a message that is safe to show."""


def _digest(row_id: int, user_id: int, calling_code: str, mobile: str, code: str) -> str:
    message = f"{row_id}|{user_id}|{calling_code}|{mobile}|{code}"
    return hmac.new(settings.SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()


def _wrong_key(row_id: int) -> str:
    return f"mobile-otp-wrong:{row_id}"


def may_act_without_login(user: User) -> bool:
    """Vendor sign-up happens before the account exists in the app: only a never-activated account qualifies."""
    if user.user_type != "supplier" or user.is_account_activate or user.is_deleted:
        return False  # only a vendor applicant: customers, staff and sub-admin drafts are never aimed at by a guest
    return not UserBusinessDetail.objects.filter(user=user, mobile_verified=True).exists()


def send_code(*, target: User, calling_code: str, mobile: str, language: str = "en") -> tuple[int, str]:
    """Starts the proof of a phone number for `target`. Returns (the id the confirm step needs, "sms" | "email")."""
    if normalise(calling_code, mobile) is None:
        raise MobileOtpError("The mobile is not valid.")
    if bump(f"mobile-otp-sends:{target.pk}", 3600) > MAX_SENDS_PER_HOUR:
        raise MobileOtpError("Too many codes were requested. Please try again later.")
    code = f"{secrets.randbelow(900000) + 100000}"
    now = timezone.now()
    with transaction.atomic():
        row = (
            UserBusinessDetail.objects.select_for_update().filter(user=target, is_deleted=False).order_by("id").first()
        )
        if row is None:
            row = UserBusinessDetail(user=target, created_at=now)
        row.calling_code, row.mobile, row.mobile_verified, row.updated_at = calling_code, mobile, False, now
        row.otp = ""
        row.save()
        row.otp = _digest(row.pk, target.pk, calling_code, mobile, code)
        row.save(update_fields=["otp"])
    cache.delete(_wrong_key(row.pk))
    if send_sms(calling_code, mobile, SMS_TEXT.get(language, SMS_TEXT["en"]).format(code=code)):
        return row.pk, "sms"
    subject, body = MAIL_TEXT.get(language, MAIL_TEXT["en"])  # the text could not be sent: the account's email instead
    send_mail(
        subject,
        body.format(name=target.first_name or target.email, code=code, minutes=CODE_MINUTES),
        settings.DEFAULT_FROM_EMAIL,
        [target.email],
    )
    return row.pk, "email"


def confirm_code(*, row_id, code: str, actor: User | None) -> User:
    """Checks the code and, when right, makes the proven number the account's number. Returns the account."""
    wrong = MobileOtpError("Your otp is incorrect.")  # one answer for every refusal: nothing to learn about other ids
    if not str(row_id).isascii() or not str(row_id).isdigit() or len(str(row_id)) > 9:
        raise wrong
    burned = False
    with transaction.atomic():
        row = (
            UserBusinessDetail.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(pk=int(row_id))
            .first()
        )
        if row is None or row.user is None or not row.otp:
            raise wrong
        if actor is not None:
            if row.user_id != actor.pk:
                raise wrong
        elif not may_act_without_login(row.user):
            raise wrong
        if timezone.now() > (row.updated_at or timezone.now()) + timedelta(minutes=CODE_MINUTES):
            raise MobileOtpError("Your OTP has expired.")
        expected = _digest(row.pk, row.user_id, row.calling_code or "", row.mobile or "", (code or "").strip())
        if not hmac.compare_digest(row.otp, expected):
            tries = bump(_wrong_key(row.pk), CODE_MINUTES * 60)
            if tries < MAX_WRONG_CODES:
                raise wrong
            row.otp = ""  # five wrong guesses: a new code must be asked for
            row.save(update_fields=["otp"])
            burned = True  # the refusal is raised AFTER the block: raising inside would roll the burn back
        else:
            now = timezone.now()
            row.otp, row.mobile_verified, row.updated_at = "", True, now
            row.save(update_fields=["otp", "mobile_verified", "updated_at"])
            user = row.user
            user.calling_code, user.mobile, user.updated_at = row.calling_code, row.mobile, now
            user.save(update_fields=["calling_code", "mobile", "updated_at"])
    if burned:
        raise MobileOtpError("Too many wrong codes. Please ask for a new code.")
    cache.delete(_wrong_key(row.pk))
    return user
