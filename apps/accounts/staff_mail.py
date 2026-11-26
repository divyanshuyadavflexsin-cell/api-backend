"""The mail a new staff member or sub admin gets. Laravel mailed a six digit password made with `rand()` (guessable, and
kept in the mailbox for ever). Here no password is created: the mail sends the person to "Forgot password"."""

from django.conf import settings
from django.core.mail import send_mail

TEXT = {
    "en": {
        "subject": "New Staff Member created successfully!",
        "body": (
            "Hello {name},\n\nA {account} account was created for you ({email}).\n\n"
            "To choose your password, open {url}/forgot-password and enter this email address. "
            "You will get a code by email.\n\nThen sign in at {url}/login."
        ),
    },
    "es": {
        "subject": "¡Nuevo miembro del personal creado con éxito!",
        "body": (
            "Hola {name},\n\nSe creó una cuenta de {account} para usted ({email}).\n\n"
            "Para elegir su contraseña, abra {url}/forgot-password e ingrese este correo. "
            "Recibirá un código por correo.\n\nLuego inicie sesión en {url}/login."
        ),
    },
}


ACCOUNTS = {"en": {}, "es": {"staff": "personal", "sub admin": "subadministrador"}}


def send_invitation(*, email: str, name: str, language: str = "en", account: str = "staff") -> None:
    """`account` is what the person is: "staff" or "sub admin" (Spanish: personal, subadministrador)."""
    text = TEXT.get(language, TEXT["en"])
    account = ACCOUNTS[language if language in ACCOUNTS else "en"].get(account, account)
    url = settings.ADMIN_URL.rstrip("/")
    send_mail(
        text["subject"],
        text["body"].format(name=name or email, email=email, url=url, account=account),
        settings.DEFAULT_FROM_EMAIL,
        [email],
        fail_silently=True,  # the staff member exists either way; a mail server hiccup must not undo it
    )
