"""The mail a new staff member or sub admin gets. Laravel mailed a six digit password made with `rand()` (guessable, and
kept in the mailbox for ever). Here no password is created: the mail sends the person to "Forgot password"."""

from django.conf import settings

from apps.common import branded_mail as mail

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

# The words of the HTML mail (Laravel `Supplier/email/en/staff-register`, without the password it used to mail).
HTML = {
    "en": {
        "hello": "Hello {name},",
        "welcome": "Welcome to Pantheia!",
        "created": "A {account} account was created for you ({email}).",
        "choose": (
            "To choose your password, open {forgot} and enter this email address. You will get a code by email."
        ),
        "login": "Then sign in at {login}.",
        "videos": (
            "Instructional videos and tutorials are readily available in the Tutorial section of the Dashboard. If "
            "preferred, please reach out to our {help} to coordinate a video conference to guide you or your staff "
            "through the customization process."
        ),
        "trouble": (
            "If you have any questions or trouble logging in, please do not hesitate to contact our {help} or email "
            "us at {support}."
        ),
    },
    "es": {
        "hello": "Hola {name},",
        "welcome": "¡Bienvenido a Pantheia!",
        "created": "Se creó una cuenta de {account} para ti ({email}).",
        "choose": ("Para elegir tu contraseña, abre {forgot} e ingresa este correo. Recibirás un código por correo."),
        "login": "Luego inicia sesión en {login}.",
        "videos": (
            "Los videos y tutoriales están disponibles en la sección de Tutoriales del Panel. Si prefieres, por favor "
            "contacta a nuestro {help} para coordinar una videoconferencia que te guíe a ti o a tu personal a través "
            "del proceso de personalización."
        ),
        "trouble": (
            "Si tienes alguna pregunta o problemas para iniciar sesión, no dudes en contactar a nuestro {help} o "
            "escribirnos a {support}."
        ),
    },
}


def send_invitation(*, email: str, name: str, language: str = "en", account: str = "staff") -> None:
    """`account` is what the person is: "staff" or "sub admin" (Spanish: personal, subadministrador)."""
    text = TEXT.get(language, TEXT["en"])
    language = language if language in TEXT else "en"
    account = ACCOUNTS[language].get(account, account)
    url = settings.ADMIN_URL.rstrip("/")
    w = HTML[language]
    page = (
        mail.greeting(w["hello"].format(name=name or email))
        + mail.paragraph(w["welcome"])
        + mail.paragraph(w["created"].format(account=mail.escape(account), email=mail.escape(email)))
        + mail.paragraph(w["choose"].format(forgot=mail.link(f"{url}/forgot-password")))
        + mail.paragraph(w["login"].format(login=mail.link(f"{url}/login")))
        + mail.paragraph(w["videos"].format(help=mail.help_center(language)))
        + mail.paragraph(w["trouble"].format(help=mail.help_center(language), support=mail.support_link()))
    )
    mail.send(
        subject=text["subject"],
        to=email,
        language=language,
        text=text["body"].format(name=name or email, email=email, url=url, account=account),
        body_html=page,
        fail_silently=True,  # the staff member exists either way; a mail server hiccup must not undo it
    )
