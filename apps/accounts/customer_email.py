"""Changing a customer's email, with a code sent to the new address (Laravel `send_otp` and
`otp_verify_to_change_email`).

Laravel stored a plain code that was not tied to an address and never expired, and the confirm step took the new
email from the request: a code asked for one address could set any other address on any account. Here the code is a
keyed hash of the customer, the new address and the code, valid 15 minutes, and five wrong tries burn it."""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.authn.models import AccessToken
from apps.common import branded_mail as mail
from apps.common.attempts import bump

from .customer_scopes import customers_visible_to
from .models import User, UserToken
from .people import PersonError, sign_out

CODE_MINUTES = 15
MAX_WRONG_CODES = 5
# Nothing else uses this kind of token, so a pending email change never clashes with a password reset (`forgot_token`).
TOKEN_TYPE = "login_token"  # noqa: S105 (the name of a kind of token, not a password)

TEXT = {
    "en": {
        "code_subject": "OTP for Edit Profile, Pantheia!!",
        "code_body": (
            "Hello {name},\n\nYour verification code to change your email is {code}. "
            "It is valid for {minutes} minutes.\nIf you did not ask for it, ignore this email."
        ),
        "done_subject": "Email Updated Successfully",
        "done_body": "Hello {name},\n\nThe email of your account was changed to {email}.",
    },
    "es": {
        "code_subject": "¡OTP para editar el perfil, Pantheia!",
        "code_body": (
            "Hola {name},\n\nTu código de verificación para cambiar tu correo es {code}. "
            "Es válido durante {minutes} minutos.\nSi no lo pediste, ignora este correo."
        ),
        "done_subject": "Correo actualizado con éxito",
        "done_body": "Hola {name},\n\nEl correo de tu cuenta se cambió a {email}.",
    },
}


# The words of the HTML mails (Laravel `Supplier/email/{en,es}/otp-mailer` and `forgot-password-changed`).
HTML = {
    "en": {
        "hello": "Hello {name},",
        "email": "Email:",
        "use": (
            "To authenticate your request, please use the following 6 digit {otp} to complete verification and get "
            "started:"
        ),
        "otp": "One Time Passcode (OTP)",
        "once": (
            "Be advised that this passcode can only be used once and will expire after {minutes} minutes. "
            "Please do not share this OTP with anyone."
        ),
        "unknown": (
            "If you do not recognize this request, please {reset} and contact our {help} immediately for more "
            "information."
        ),
        "reset": "reset your password",
        "changed": "The email of your account was changed to {email}.",
        "not_you": (
            "If you did not authorize or recognize this activity, please {reset} and contact our {help} immediately in "
            "case your account may have been compromised."
        ),
    },
    "es": {
        "hello": "Hola {name},",
        "email": "Correo:",
        "use": (
            "Para autenticar tu solicitud, utiliza el siguiente código de {otp} de 6 dígitos para completar la "
            "verificación y comenzar:"
        ),
        "otp": "Un Solo Uso (OTP)",
        "once": (
            "Ten en cuenta que este código solo puede usarse una vez y expirará después de {minutes} minutos. Por "
            "favor, no compartas este OTP con nadie."
        ),
        "unknown": (
            "Si no reconoces esta solicitud, por favor {reset} y contacta de inmediato con nuestro {help} para más "
            "información."
        ),
        "reset": "restablece tu contraseña",
        "changed": "El correo de tu cuenta se cambió a {email}.",
        "not_you": (
            "Si no autorizaste o reconoces esta actividad, por favor {reset} y contacta de inmediato con nuestro "
            "{help} en caso de que tu cuenta haya sido comprometida."
        ),
    },
}


def _reset_link(w: dict) -> str:
    return mail.link(f"{settings.ADMIN_URL.rstrip('/')}/forgot-password", w["reset"])


def _digest(customer_id: int, email: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{customer_id}|{email}|{code}".encode(), hashlib.sha256).hexdigest()


def _attempts_key(customer_id: int) -> str:
    return f"email-change-attempts:{customer_id}"


def _customer(actor, country_id: int, customer_id) -> User:
    customer = customers_visible_to(actor, country_id).filter(pk=customer_id).first()
    if customer is None:
        raise PersonError("User not found")
    return customer


def is_change(customer: User, email: str) -> bool:
    return bool(email) and email.lower() != (customer.email or "").lower()


def check_available(customer: User, email: str) -> None:
    """Refuses an address that is already someone's (deleted accounts keep theirs, as in every other screen)."""
    if User.objects.filter(email__iexact=email).exclude(pk=customer.pk).exists():
        raise PersonError("This mail is already Taken.")


def send_code(customer: User, email: str, language: str = "en") -> None:
    """Mails a new code to the new address. An older code stops working."""
    code = f"{secrets.randbelow(900000) + 100000}"
    now = timezone.now()
    with transaction.atomic():
        UserToken.objects.filter(user=customer, token_type=TOKEN_TYPE).delete()
        UserToken.objects.create(
            user=customer,
            token_type=TOKEN_TYPE,
            token=_digest(customer.pk, email.lower(), code),
            valid_to=now + timedelta(minutes=CODE_MINUTES),
            created_at=now,
            updated_at=now,
        )
    cache.delete(_attempts_key(customer.pk))
    text = TEXT.get(language, TEXT["en"])
    w = HTML[language if language in HTML else "en"]
    name = customer.first_name or email
    page = (
        mail.greeting(w["hello"].format(name=name))
        + mail.paragraph(f"<strong>{w['email']}</strong> {mail.escape(email)}", "font-size: 14px; color: #555;")
        + mail.paragraph(w["use"].format(otp=mail.bold(w["otp"])))
        + mail.highlight(code)
        + mail.paragraph(w["once"].format(minutes=CODE_MINUTES))
        + mail.paragraph(w["unknown"].format(reset=_reset_link(w), help=mail.help_center(language)))
    )
    mail.send(
        subject=text["code_subject"],
        to=email,
        language=language,
        text=text["code_body"].format(name=name, code=code, minutes=CODE_MINUTES),
        body_html=page,
    )


def request_change(*, actor, country_id: int, customer_id, email: str, language: str = "en") -> None:
    """Asks for a code for an address (the edit form does this itself when the email is changed)."""
    _request(_customer(actor, country_id, customer_id), email, language)


def _request(customer: User, email: str, language: str) -> None:
    if not is_change(customer, email):
        raise PersonError("This mail is already verified and saved to your account.")
    check_available(customer, email)
    send_code(customer, email, language)


def request_own_change(customer: User, email: str, language: str = "en") -> None:
    """The shopper changes THEIR OWN email (storefront profile): same rules, no admin scope involved.

    At most five codes an hour per account, so the form cannot be used to flood an inbox."""
    if bump(f"email-change-sends:{customer.pk}", 3600) > 5:
        raise PersonError("Too many codes were requested. Please try again later.")
    _request(customer, email, language)


def confirm_change(*, actor, country_id: int, customer_id, email: str, code: str, language: str = "en") -> None:
    """Sets the new email if the code is the one sent to exactly that address, and signs the customer out."""
    _confirm(_customer(actor, country_id, customer_id), email, code, language)


def confirm_own_change(customer: User, email: str, code: str, language: str = "en", keep_token=None) -> None:
    """The shopper confirms the new email of THEIR OWN account. The `id` the page sends is not used."""
    _confirm(customer, email, code, language, keep_token)


def _confirm(customer: User, email: str, code: str, language: str, keep_token=None) -> None:
    email = (email or "").strip().lower()
    row = UserToken.objects.filter(user=customer, token_type=TOKEN_TYPE).order_by("-id").first()
    if row is None or not email:
        raise PersonError("Something went with your details.")
    if timezone.now() > row.valid_to:
        raise PersonError("Your OTP has expired.")
    if not hmac.compare_digest(row.token or "", _digest(customer.pk, email, (code or "").strip())):
        wrong = bump(_attempts_key(customer.pk), CODE_MINUTES * 60)
        if wrong >= MAX_WRONG_CODES:
            row.delete()  # five wrong guesses: a new code must be asked for
            raise PersonError("Too many wrong codes. Please ask for a new code.")
        raise PersonError("Something went with your details.")
    check_available(customer, email)
    old = customer.email
    try:
        with transaction.atomic():
            customer.email, customer.updated_at = email, timezone.now()
            customer.save(update_fields=["email", "updated_at"])
            UserToken.objects.filter(user=customer, token_type=TOKEN_TYPE).delete()
    except IntegrityError:  # somebody took the address between the check and the save
        raise PersonError("This mail is already Taken.") from None
    cache.delete(_attempts_key(customer.pk))
    if keep_token is None:
        sign_out(customer)  # the email is how they sign in: the old sessions end
    else:  # the shopper changing their OWN e-mail stays signed in on this device; every other session ends
        AccessToken.objects.filter(user=customer, revoked_at__isnull=True).exclude(pk=keep_token.pk).update(
            revoked_at=timezone.now()
        )
    text = TEXT.get(language, TEXT["en"])
    w = HTML[language if language in HTML else "en"]
    name = customer.first_name or email
    page = (
        mail.greeting(w["hello"].format(name=name))
        + mail.paragraph(w["changed"].format(email=mail.escape(email)))
        + mail.paragraph(w["not_you"].format(reset=_reset_link(w), help=mail.help_center(language)))
    )
    mail.send(
        subject=text["done_subject"],
        to=old,
        language=language,
        text=text["done_body"].format(name=name, email=email),
        body_html=page,
        fail_silently=True,
    )
