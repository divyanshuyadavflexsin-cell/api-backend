# ruff: noqa: E501
"""Forgot, verify and reset password (Laravel `send_forget_password_token`, `verify_otp` and `reset_password`).

The Laravel flow had two holes. `reset_password` only asked for a `user_id` and a new password: it never checked that
the code had been verified, so anyone could set the password of any account (the admin's too) by guessing ids. And
`verify_otp` let a client try all one million six-digit codes. Here:

1. `forget_password` emails a 6 digit code, valid 15 minutes. Only a hash is stored.
2. `verify_otp` checks it (five wrong tries burn the code) and hands back a one-time `reset_token`.
3. `reset_password` needs that `reset_token`, changes the password and signs the account out everywhere.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.accounts.models import User, UserToken
from apps.common import branded_mail as mail
from apps.common.attempts import bump

from .models import AccessToken

CODE_MINUTES = 15
CODE_COOLDOWN_SECONDS = 60
MAX_WRONG_CODES = 5
TOKEN_TYPE = "forgot_token"  # noqa: S105 (the name of a kind of token, not a password)

TEXT = {
    "en": {
        "code_subject": "Let's reset your password!",
        "code_body": (
            "Hello {name},\n\nYour verification code is {code}. It is valid for {minutes} minutes.\n"
            "If you did not ask for it, ignore this email."
        ),
        "done_subject": "Your password has been changed!",
        "done_body": "Hello {name},\n\nYour password was just changed. If this was not you, contact support at once.",
        "signup_subject": "User Signup",
        "signup_body": (
            "Hello {name},\n\nWelcome! Your verification code is {code}. It is valid for {minutes} minutes.\n"
            "If you did not create this account, ignore this email."
        ),
        "verify_subject": "Verify it's you!",
        "verify_body": (
            "Hello {name},\n\nYour verification code is {code}. It is valid for {minutes} minutes.\n"
            "If you did not ask for it, ignore this email."
        ),
    },
    "es": {
        "code_subject": "¡Vamos a restablecer tu contraseña!",
        "code_body": (
            "Hola {name},\n\nTu código de verificación es {code}. Es válido durante {minutes} minutos.\n"
            "Si no lo pediste, ignora este correo."
        ),
        "done_subject": "¡Tu contraseña ha sido cambiada!",
        "done_body": (
            "Hola {name},\n\nTu contraseña acaba de cambiar. Si no fuiste tú, contacta con soporte de inmediato."
        ),
        "signup_subject": "Registro de usuario",
        "signup_body": (
            "Hola {name},\n\n¡Bienvenido! Tu código de verificación es {code}. Es válido durante {minutes} minutos.\n"
            "Si no creaste esta cuenta, ignora este correo."
        ),
        "verify_subject": "¡Verifica tu identidad!",
        "verify_body": (
            "Hola {name},\n\nTu código de verificación es {code}. Es válido durante {minutes} minutos.\n"
            "Si no lo pediste, ignora este correo."
        ),
    },
}


# The words of the HTML mails (Laravel `Supplier/email/{en,es}/forgot-password` and `forgot-password-changed`).
HTML = {
    "en": {
        "hello": "Hello {name},",
        "asked": "We received a request to reset your account password.",
        "use": (
            "To authenticate your request, please use the following 6 digit {otp} to complete verification and proceed:"
        ),
        "otp": "One Time Passcode (OTP)",
        "once": (
            "Be advised that this passcode can only be used once and will expire after {minutes} minutes. "
            "Please do not share this OTP with anyone."
        ),
        "ignore": (
            "If you did not request or recognize this activity, you can ignore this email and your password will not "
            "be changed, but you may want to review your recent account access for any unusual activity."
        ),
        "help": "We're here to help. Contact our {help} for more information.",
        "changed": "Your password has been recently updated or changed.",
        "not_you": (
            "If you did not authorize or recognize this activity, please {reset} and contact our {help} immediately in "
            "case your account may have been compromised."
        ),
        "reset": "reset your password",
        "welcome": "Welcome to Pantheia!",
        "start": (
            "To authenticate your request, please use the following 6 digit {otp} to complete verification and get "
            "started:"
        ),
        "unknown": (
            "If you do not recognize this request, please {reset} and contact our {help} immediately for more "
            "information."
        ),
    },
    "es": {
        "hello": "Hola {name},",
        "asked": "Hemos recibido una solicitud para restablecer la contraseña de tu cuenta.",
        "use": (
            "Para autenticar tu solicitud, utiliza el siguiente código de {otp} de 6 dígitos para completar la "
            "verificación y continuar:"
        ),
        "otp": "Un Solo Uso (OTP)",
        "once": (
            "Ten en cuenta que este código solo puede usarse una vez y expirará después de {minutes} minutos. Por "
            "favor, no compartas este OTP con nadie."
        ),
        "ignore": (
            "Si no solicitaste o no reconoces esta actividad, puedes ignorar este correo y tu contraseña no será "
            "cambiada, pero quizá quieras revisar los accesos recientes a tu cuenta por cualquier actividad inusual."
        ),
        "help": "Estamos aquí para ayudarte. Contacta con nuestro {help} para obtener más información.",
        "changed": "Tu contraseña ha sido actualizada o cambiada recientemente.",
        "not_you": (
            "Si no autorizaste o reconoces esta actividad, por favor {reset} y contacta de inmediato con nuestro "
            "{help} en caso de que tu cuenta haya sido comprometida."
        ),
        "reset": "restablece tu contraseña",
        "welcome": "¡Bienvenido a Pantheia!",
        "start": (
            "Para autenticar tu solicitud, utiliza el siguiente código de {otp} de 6 dígitos para completar la "
            "verificación y comenzar:"
        ),
        "unknown": (
            "Si no reconoces esta solicitud, por favor {reset} y contacta de inmediato con nuestro {help} para más "
            "información."
        ),
    },
}


def _code_html(user: User, code: str, language: str, kind: str = "code") -> str:
    """The mail with a code: `code` is a password reset, `signup` a new account and `verify` a check that it is you."""
    language = language if language in HTML else "en"
    w = HTML[language]
    help_center = w["help"].format(help=mail.help_center(language))
    reset = mail.link(f"{settings.ADMIN_URL.rstrip('/')}/forgot-password", w["reset"])
    otp = mail.bold(w["otp"])
    once = mail.paragraph(w["once"].format(minutes=CODE_MINUTES))
    hello = mail.greeting(w["hello"].format(name=_name(user)))
    if kind == "signup":
        return (
            hello
            + mail.paragraph(w["welcome"])
            + mail.paragraph(w["start"].format(otp=otp))
            + mail.highlight(code)
            + once
            + mail.paragraph(w["unknown"].format(reset=reset, help=mail.help_center(language)))
        )
    if kind == "verify":
        return (
            hello
            + mail.paragraph(w["use"].format(otp=otp))
            + mail.highlight(code)
            + once
            + mail.paragraph(w["ignore"])
            + mail.paragraph(help_center)
        )
    return (
        hello
        + mail.paragraph(w["asked"])
        + mail.paragraph(w["use"].format(otp=otp))
        + mail.highlight(code)
        + once
        + mail.paragraph(w["ignore"])
        + mail.paragraph(help_center)
    )


def _changed_html(user: User, language: str) -> str:
    language = language if language in HTML else "en"
    w = HTML[language]
    reset = mail.link(f"{settings.ADMIN_URL.rstrip('/')}/forgot-password", w["reset"])
    return (
        mail.greeting(w["hello"].format(name=_name(user)))
        + mail.paragraph(w["changed"])
        + mail.paragraph(w["not_you"].format(reset=reset, help=mail.help_center(language)))
    )


class ResetError(ValueError):
    """A refusal with a message that is safe to show."""


def _digest(value: str) -> str:
    """What is stored instead of the code or the reset token: a keyed hash, so the table alone is useless."""
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def _text(language: str) -> dict[str, str]:
    return TEXT.get(language, TEXT["en"])


def _name(user: User) -> str:
    """The name for the greeting. It is typed by the customer at sign-up, so line breaks and length are removed."""
    cleaned = " ".join((user.first_name or "").split())[:60]
    return cleaned or user.email


PURPOSES = {"reset": "code", "signup": "signup", "verify": "verify"}  # which e-mail text a code is sent with


def request_code(email: str, language: str = "en", purpose: str = "reset") -> str:
    """Emails a new code to a registered address (an older code stops working).

    The same code serves password reset, sign-up confirmation and "verify it's you" (Laravel kept them all in one
    token kind too); only the e-mail wording differs."""
    user = User.objects.filter(email__iexact=email, is_deleted=False).first()
    if user is None:
        raise ResetError("This email is not registered with us.")
    if bump(f"code-requested:{user.pk}", CODE_COOLDOWN_SECONDS) > 1:
        # one code a minute per account: otherwise anyone can keep killing a pending code, mail-bomb an inbox, or
        # take four fresh guesses at every new code
        raise ResetError("Please wait a minute before asking for another code.")
    code = f"{secrets.randbelow(900000) + 100000}"
    UserToken.objects.filter(user=user, token_type=TOKEN_TYPE).delete()
    now = timezone.now()
    UserToken.objects.create(
        user=user,
        token_type=TOKEN_TYPE,
        token=_digest(code),
        valid_to=now + timedelta(minutes=CODE_MINUTES),
        created_at=now,
        updated_at=now,
    )
    cache.delete(_attempts_key(user.pk))
    text = _text(language)
    kind = PURPOSES.get(purpose, "code")
    mail.send(
        subject=text[f"{kind}_subject"],
        to=user.email,
        language=language,
        text=text[f"{kind}_body"].format(name=_name(user), code=code, minutes=CODE_MINUTES),
        body_html=_code_html(user, code, language, kind),
    )
    return code


def _attempts_key(user_id: int) -> str:
    return f"password-code-attempts:{user_id}"


def verify_code(email: str, code: str) -> tuple[User, str]:
    """Checks the code. Returns the user and a one-time `reset_token` for the last step."""
    user = User.objects.filter(email__iexact=email, is_deleted=False).first()
    row = UserToken.objects.filter(user=user, token_type=TOKEN_TYPE).order_by("-id").first() if user else None
    if user is None or row is None or row.is_verified:
        raise ResetError(
            "Your otp does not match."
        )  # the same words as a wrong code: no hint whether the address exists
    if timezone.now() > row.valid_to:
        raise ResetError("Your OTP has expired.")
    if not hmac.compare_digest(row.token or "", _digest(code.strip())):
        wrong = bump(_attempts_key(user.pk), CODE_MINUTES * 60)
        if wrong >= MAX_WRONG_CODES:
            row.delete()  # five wrong guesses: the code is dead, a new one must be asked for
            cache.delete(f"code-requested:{user.pk}")  # ... and may be asked for at once
            raise ResetError("Too many wrong codes. Please ask for a new code.")
        raise ResetError("Your otp does not match.")
    secret = secrets.token_urlsafe(32)
    row.token, row.is_verified = _digest(secret), True
    row.valid_to = timezone.now() + timedelta(minutes=CODE_MINUTES)
    row.save(update_fields=["token", "is_verified", "valid_to"])
    cache.delete(_attempts_key(user.pk))
    return user, secret


def reset_password(user_id: int, reset_token: str, new_password: str, language: str = "en") -> None:
    """Sets the new password if the reset token (from `verify_code`) is right. The token works once."""
    user = User.objects.filter(pk=user_id, is_deleted=False).first()
    row = (
        UserToken.objects.filter(user=user, token_type=TOKEN_TYPE, is_verified=True).order_by("-id").first()
        if user
        else None
    )
    if row is None:
        raise ResetError("Something does not match.")
    if reset_token:
        if not hmac.compare_digest(row.token or "", _digest(reset_token)):
            raise ResetError("Something does not match.")
    elif not settings.RESET_TOKEN_OPTIONAL:
        raise ResetError("Something does not match.")
    # With RESET_TOKEN_OPTIONAL (compatibility with the old Angular reset screen, which never sends the token) the proof
    # is "this account's code was verified and is not expired"; the verified row is single use either way.
    if timezone.now() > row.valid_to:
        raise ResetError("Your OTP has expired.")
    user.set_password(new_password)
    user.save(update_fields=["password"])
    UserToken.objects.filter(user=user, token_type=TOKEN_TYPE).delete()
    AccessToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())
    _notify_changed(user, language)


def change_password(user: User, current: str, new_password: str, keep_token=None) -> None:
    """A signed-in user changes their own password. Their other sessions are signed out."""
    if not user.check_password(current):
        raise ResetError("Your current password does not match.")
    user.set_password(new_password)
    user.save(update_fields=["password"])
    others = AccessToken.objects.filter(user=user, revoked_at__isnull=True)
    if keep_token is not None:
        others = others.exclude(pk=keep_token.pk)
    others.update(revoked_at=timezone.now())
    _notify_changed(user, "en")


def _notify_changed(user: User, language: str) -> None:
    text = _text(language)
    try:
        mail.send(
            subject=text["done_subject"],
            to=user.email,
            language=language,
            text=text["done_body"].format(name=_name(user)),
            body_html=_changed_html(user, language),
        )
    except Exception:  # the password is already changed; a mail failure must not undo that
        import logging

        logging.getLogger(__name__).warning("Password changed, but the notice to user %s was not sent", user.pk)
