"""The mails a vendor gets about its application: approved, not approved (with the reviewer's comments), and a request
for more information (with the link to correct the application)."""

from django.conf import settings
from django.core.mail import send_mail

SECTIONS = {
    "0": {"en": "Business Details", "es": "Detalles del negocio"},
    "1": {"en": "Bank Details", "es": "Detalles bancarios"},
    "2": {"en": "Tax Details", "es": "Detalles fiscales"},
    "3": {"en": "Verification Details", "es": "Detalles de verificación"},
}

TEXT = {
    "en": {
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


def _send(email: str, subject: str, body: str) -> None:
    # the decision is already saved: a mail server hiccup must not undo it
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [email], fail_silently=True)


def send_application_mail(
    *,
    kind: str,
    email: str,
    name: str,
    language: str = "en",
    grouped: dict[str, list[str]] | None = None,
    link: str = "",
) -> None:
    """`kind` is "approved", "denied" or "more"."""
    text = TEXT.get(language, TEXT["en"])
    language = language if language in TEXT else "en"
    body = text[f"{kind}_body"].format(
        name=name or email,
        url=settings.STOREFRONT_URL.rstrip("/"),
        comments=_comments(grouped or {}, language),
        link=link,
    )
    _send(email, text[f"{kind}_subject"], body)
