# ruff: noqa: E501
"""The mails a vendor gets about its application: received, approved, not approved (with the reviewer's comments), and a
request for more information (with the link to correct the application)."""

from django.conf import settings

from apps.common import branded_mail as mail

SECTIONS = {
    "0": {"en": "Business Details", "es": "Detalles del negocio"},
    "1": {"en": "Bank Details", "es": "Detalles bancarios"},
    "2": {"en": "Tax Details", "es": "Detalles fiscales"},
    "3": {"en": "Verification Details", "es": "Detalles de verificación"},
}

TEXT = {
    "en": {
        "received_subject": "Vendor application received!",
        "received_body": "Hello {name},\n\nWe received your vendor application. Our team will review it and write to you soon.",
        "approved_subject": "Congratulations, your account is approved!",
        "approved_body": "Hello {name},\n\nYour vendor application was approved. You can sign in at {url}/login.",
        "denied_subject": "We are sorry, but your account was not approved",
        "denied_body": "Hello {name},\n\nWe could not approve your vendor application.{comments}",
        "more_subject": "Additional information required",
        "more_body": (
            "Hello {name},\n\nWe need more information to review your vendor application.{comments}\n\n"
            "Please correct your application here: {link}"
        ),
        "comments": "\n\nOur comments:",
    },
    "es": {
        "received_subject": "¡Solicitud de proveedor recibida!",
        "received_body": "Hola {name},\n\nRecibimos tu solicitud de vendedor. Nuestro equipo la revisará y te escribirá pronto.",
        "approved_subject": "¡Felicidades, tu cuenta ha sido aprobada!",
        "approved_body": "Hola {name},\n\nTu solicitud de vendedor fue aprobada. Puedes iniciar sesión en {url}/login.",
        "denied_subject": "Lo sentimos, pero tu cuenta no fue aprobada",
        "denied_body": "Hola {name},\n\nNo pudimos aprobar tu solicitud de vendedor.{comments}",
        "more_subject": "Información adicional requerida",
        "more_body": (
            "Hola {name},\n\nNecesitamos más información para revisar tu solicitud de vendedor.{comments}\n\n"
            "Corrige tu solicitud aquí: {link}"
        ),
        "comments": "\n\nNuestros comentarios:",
    },
}


def _comments(grouped: dict[str, list[str]], language: str) -> str:
    """The reviewer's comments, under the name of the part of the application they are about."""
    if not grouped:
        return ""
    lines = [TEXT[language]["comments"]]
    for section, comments in grouped.items():
        lines.append(f"\n{section}:")
        lines.extend(f"  - {c}" for c in comments)
    return "\n".join(lines)


# The words of the HTML mails (Laravel `Supplier/email/{en,es}/account-approval-mailer`, `account-denied-mailer` and
# `additional-info-required`). The plain text above is what a mail program without HTML shows.
HTML = {
    "en": {
        "hello": "Hello {name},",
        "dear": "Dear {name},",
        "welcome": "Congratulations and welcome to the Pantheia community!",
        "username": (
            "Please find below the Username to log into your Vendor Dashboard, where you can begin customizing your "
            "stores, staff and products within the Pantheia universe to start selling!"
        ),
        "login": "Use the following link to log in:",
        "videos": (
            "Instructional videos and tutorials are readily available in the Tutorial section of the Dashboard. If you "
            "prefer, please reach out to our {help} to coordinate a video conference to guide you and your staff "
            "through the customization process."
        ),
        "trouble": (
            "If you have any questions or trouble logging in, please do not hesitate to contact our {help} or email "
            "us at {support}."
        ),
        "denied_intro": (
            "We regret to inform you that, after carefully reviewing your vendor account application, we were unable "
            "to approve your account for the following reasons:"
        ),
        "denied_after": (
            "Nevertheless, if these issues should be resolved or amended, we would be happy to reconsider your "
            "application."
        ),
        "denied_questions": (
            "If you have any questions or doubts about this notification, please contact our {help} or email us at "
            "{support}."
        ),
        "more_intro": (
            "Upon reviewing your vendor account application, we appreciate your assistance in providing the following "
            "information to continue the account process:"
        ),
        "more_edit": "You can edit and resubmit your application by clicking the link below:",
        "more_link": "Edit My Account Application",
        "more_alt": (
            "Alternatively, you may submit the requested documentation by emailing our Support Team at {support}. "
            "We will confirm receipt of your email once received."
        ),
        "more_questions": (
            "If you have any questions or concerns about this request for additional information, your account process "
            "or status, please feel free to contact our {help} or email us at {support}."
        ),
        "more_notice": (
            "NOTICE: Do not share your account application link with anyone, even if they claim to represent Pantheia."
        ),
    },
    "es": {
        "hello": "Hola {name},",
        "dear": "Estimado {name},",
        "welcome": "¡Felicidades y bienvenido a la comunidad de Pantheia!",
        "username": (
            "A continuación, encontrarás las credenciales para iniciar sesión en tu Panel de Proveedor, donde podrás "
            "comenzar a personalizar tus tiendas, personal y productos dentro del universo Pantheia para empezar a "
            "vender."
        ),
        "login": "Usa el siguiente enlace para iniciar sesión:",
        "videos": (
            "Los videos y tutoriales están disponibles en la sección de Tutoriales del Panel. Si prefieres, por favor "
            "contacta a nuestro {help} para coordinar una videoconferencia que guíe a ti y a tu personal a través del "
            "proceso de personalización."
        ),
        "trouble": (
            "Si tienes alguna pregunta o problemas para iniciar sesión, no dudes en contactar a nuestro {help} o "
            "escribirnos a {support}."
        ),
        "denied_intro": (
            "Lamentamos informarte que, después de revisar cuidadosamente tu solicitud de cuenta de proveedor, no "
            "pudimos aprobar tu cuenta por las siguientes razones:"
        ),
        "denied_after": (
            "No obstante, si estos asuntos se resuelven o corrigen, estaremos encantados de reconsiderar tu solicitud."
        ),
        "denied_questions": (
            "Si tienes alguna pregunta o duda sobre esta notificación, por favor contacta a nuestro {help} o envíanos "
            "un correo electrónico a {support}."
        ),
        "more_intro": (
            "Tras revisar tu solicitud de cuenta de proveedor, agradecemos tu colaboración en proporcionar la "
            "siguiente información para continuar con el proceso de la cuenta:"
        ),
        "more_edit": "Puedes editar y volver a enviar tu solicitud haciendo clic en el siguiente enlace:",
        "more_link": "Editar Mi Solicitud de Cuenta",
        "more_alt": (
            "Alternativamente, puedes enviar la documentación solicitada por correo electrónico a nuestro Equipo de "
            "Soporte a {support}. Confirmaremos la recepción de tu correo una vez recibido."
        ),
        "more_questions": (
            "Si tienes alguna pregunta o inquietud sobre esta solicitud de información adicional, el proceso de tu "
            "cuenta o su estado, no dudes en contactar a nuestro {help} o escribirnos a {support}."
        ),
        "more_notice": (
            "AVISO: No compartas el enlace de tu solicitud de cuenta con nadie, aunque afirmen representar a Pantheia."
        ),
    },
}


def _html(
    kind: str, language: str, *, name: str, email: str, grouped: dict[str, list[str]], link: str
) -> tuple[str, str | None]:
    """The body of the HTML mail and, for the request for more information, its extra notice."""
    w = HTML[language]
    fill = {"help": mail.help_center(language), "support": mail.support_link()}

    def para(key: str) -> str:
        return mail.paragraph(w[key].format(**fill))

    if kind == "approved":
        admin = settings.ADMIN_URL.rstrip("/")
        return (
            mail.greeting(w["hello"].format(name=name))
            + mail.paragraph(w["welcome"])
            + mail.paragraph(w["username"])
            + mail.highlight(email)
            + mail.paragraph(f"{w['login']} {mail.link(admin)}")
            + para("videos")
            + para("trouble"),
            None,
        )
    if kind == "denied":
        return (
            mail.greeting(w["dear"].format(name=name))
            + mail.paragraph(w["denied_intro"])
            + mail.sections(grouped)
            + mail.paragraph(w["denied_after"])
            + para("denied_questions"),
            None,
        )
    return (
        mail.greeting(w["dear"].format(name=name))
        + mail.paragraph(w["more_intro"])
        + mail.sections(grouped)
        + mail.paragraph(w["more_edit"])
        + mail.paragraph(mail.link(link, w["more_link"]))
        + para("more_alt")
        + para("more_questions"),
        w["more_notice"],
    )


def send_application_mail(
    *,
    kind: str,
    email: str,
    name: str,
    language: str = "en",
    grouped: dict[str, list[str]] | None = None,
    link: str = "",
) -> None:
    """`kind` is "received", "approved", "denied" or "more"."""
    text = TEXT.get(language, TEXT["en"])
    language = language if language in TEXT else "en"
    body = text[f"{kind}_body"].format(
        name=name or email,
        url=settings.ADMIN_URL.rstrip("/") if kind == "approved" else settings.STOREFRONT_URL.rstrip("/"),
        comments=_comments(grouped or {}, language),
        link=link,
    )
    page, notice = _html(kind, language, name=name or email, email=email, grouped=grouped or {}, link=link)
    # the decision is already saved: a mail server hiccup must not undo it
    mail.send(
        subject=text[f"{kind}_subject"],
        to=email,
        language=language,
        text=body,
        body_html=page,
        notice=notice,
        fail_silently=True,
    )
