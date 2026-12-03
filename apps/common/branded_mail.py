"""The look of every mail the system sends: the Pantheia logo, a dark blue title bar, the message, the thank-you
signature, the notices, the app badges and the footer links. It is the Laravel layout (`Supplier/email/partials/
header_en|es` and `footer_en|es` plus the bottom of each template) in one place, so a mail has the same design whatever
it says.

A mail is sent with its plain text as well as the HTML, so a mail program that shows no HTML still shows the message.
Anything that comes from a person or the database is escaped before it goes into the HTML."""

from datetime import date
from email.mime.image import MIMEImage
from html import escape

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

LINK = "color: #005abf; text-decoration: none"
MUTED = "color: #888; text-decoration: none; font-size: 12px;"
LOGO_WIDTH = 226  # as wide as in the mails people receive from the live system

TEXT = {
    "en": {
        "thanks": "Thank you,",
        "team": "The Pantheia Team",
        "automated": "This is an automated message. Please do not reply.",
        "notice": (
            "NOTICE: All emails sent to or from the Pantheia.com corporate email system are subject to archival, "
            "monitoring and/or review by affiliated personnel."
        ),
        "confidential": (
            "The contents of this email message and attachments are confidential and may be legally privileged. If you "
            "are not the intended recipient, please notify the sender and delete this message and its attachments, if "
            "any."
        ),
        "address_book": "To ensure delivery to your inbox, please add {email} to your address book.",
        "download": "Download the App!",
        "links": ("Conditions of Use", "Privacy Notice", "Help", "www.pantheia.com"),
        "copyright": "© {year}, Pantheia.com, Inc. or its affiliates",
        "help_center": "Help Center",
    },
    "es": {
        "thanks": "Gracias,",
        "team": "El Equipo de Pantheia",
        "automated": "Este es un mensaje automatizado. Por favor, no respondas.",
        "notice": (
            "AVISO: Todos los correos electrónicos enviados desde o hacia el sistema corporativo de Pantheia.com están "
            "sujetos a archivo, monitoreo y/o revisión por parte del personal afiliado."
        ),
        "confidential": (
            "El contenido de este mensaje de correo electrónico y los archivos adjuntos son confidenciales y pueden "
            "estar legalmente protegidos. Si no eres el destinatario previsto, notifica al remitente y elimina este "
            "mensaje y sus archivos adjuntos, si los hubiera."
        ),
        "address_book": (
            "Para garantizar la entrega en tu bandeja de entrada, agrega {email} a tu libreta de direcciones."
        ),
        "download": "¡Descarga la aplicación!",
        "links": ("Condiciones de Uso", "Aviso de Privacidad", "Ayuda", "www.pantheia.com"),
        "copyright": "© {year}, Pantheia.com, Inc. or its affiliates",
        "help_center": "Centro de Atención",
    },
}


def _t(language: str) -> dict:
    return TEXT.get(language, TEXT["en"])


def _asset(name: str) -> str:
    return f"{settings.EMAIL_ASSET_BASE_URL.rstrip('/')}/{name}"


# ----------------------------------------------------------------------------------------------- building blocks
def paragraph(html: str, style: str = "") -> str:
    """`html` is already safe (built with `escape` and the helpers below)."""
    return f'<p style="{style}">{html}</p>' if style else f"<p>{html}</p>"


def greeting(text: str) -> str:
    return f'<p style="font-weight: bolder; font-size: 16px">{escape(text)}</p>'


def bold(text: str) -> str:
    return f'<span style="font-weight: bolder; font-size: 16px">{escape(text)}</span>'


def link(url: str, label: str | None = None) -> str:
    return f'<a href="{escape(url, quote=True)}" style="{LINK}">{escape(label if label is not None else url)}</a>'


def highlight(text: str) -> str:
    """A code or an address set big and orange in the middle of the mail."""
    style = (
        "font-family: Helvetica, Arial, sans-serif; font-size: 22px; font-weight: 900; color: #f07906; "
        "line-height: 30px; text-align: center;"
    )
    return f'<p style="{style}">{escape(text)}</p>'


def sections(grouped: dict[str, list[str]]) -> str:
    """The reviewer's comments, each list under the name of the part of the application it is about."""
    parts = []
    for name, comments in grouped.items():
        items = "".join(f"<li>{escape(c)}</li>" for c in comments)
        parts.append(f"<h5>{escape(name)}</h5><ul>{items}</ul>")
    return "".join(parts)


def help_center(language: str) -> str:
    return link(settings.HELP_CENTER_URL, _t(language)["help_center"])


def support_link() -> str:
    return link(f"mailto:{settings.SUPPORT_EMAIL}", settings.SUPPORT_EMAIL)


# ----------------------------------------------------------------------------------------------------- the layout
def _header(subject: str) -> str:
    title = escape(subject)
    return (
        '<div style="color: white; text-align: center">'
        f'<img src="{escape(_asset("logo-2.png"), quote=True)}" alt="Pantheia" width="{LOGO_WIDTH}" '
        f'style="width: {LOGO_WIDTH}px; max-width: 100%; height: auto; margin-top: 20px; display: inline-block" />'
        '<div style="background-color: #002855">'
        '<h1 style="margin: 10px 0 0 0; padding: 15px 0; font-size: 20px; color: white; '
        f"font-family: 'Calibri Light', Calibri, Arial, sans-serif; font-weight: 300;\">{title}</h1>"
        "</div></div>"
    )


def _signature(language: str) -> str:
    t = _t(language)
    return (
        "<br />"
        f'<p>{escape(t["thanks"])}<br /><span style="font-weight: bolder; font-size: 16px">{escape(t["team"])}</span>'
        f'<br /><span style="{MUTED}">{escape(t["automated"])}</span></p>'
    )


def _notices(language: str, extra_notice: str | None) -> str:
    t = _t(language)
    top = "border-top: 1px solid #ddd; padding: 15px 0px 0px 0px;"
    out = []
    if extra_notice:
        out.append(f'<p style="{MUTED} {top}">{escape(extra_notice)}</p>')
        out.append(f'<p style="{MUTED}">{escape(t["notice"])}</p>')
    else:
        out.append(f'<p style="{MUTED} {top}">{escape(t["notice"])}</p>')
    out.append(f'<p style="{MUTED}">{escape(t["confidential"])}</p>')
    book = escape(t["address_book"]).replace(
        "{email}", link(f"mailto:{settings.SUPPORT_EMAIL}", settings.SUPPORT_EMAIL)
    )
    out.append(f'<p style="{MUTED}">{book}</p>')
    return "".join(out)


def _footer(language: str) -> str:
    t = _t(language)
    store = "https://play.google.com/store"
    apple = "https://www.apple.com/app-store/"
    badge = "width: 135px; height: 40px"
    social = "width: 24px; height: 24px"

    def icon(url: str, image: str, name: str, last: bool = False) -> str:
        margin = "" if last else " margin-right: 10px;"
        return (
            f'<a href="{url}" style="text-decoration: none; color: #888;{margin}">'
            f'<img src="{escape(_asset(image), quote=True)}" alt="{name}" style="{social}" /></a>'
        )

    links = " | ".join(
        f'<a href="#" style="color: #005abf; text-decoration: none; margin: 0 5px">{escape(label)}</a>'
        for label in t["links"]
    )
    return (
        '<div style="text-align: center; font-family: Arial, sans-serif; padding-top: 20px; '
        'border-top: 1px solid #ddd;">'
        f'<p style="margin: 0; font-size: 14px">{escape(t["download"])}</p>'
        '<div style="margin: 10px 0">'
        f'<a href="{store}" style="text-decoration: none"><img alt="Google Play" style="{badge}" '
        'src="https://upload.wikimedia.org/wikipedia/commons/7/78/Google_Play_Store_badge_EN.svg" /></a> '
        f'<a href="{apple}" style="text-decoration: none"><img alt="App Store" style="{badge}" '
        'src="https://developer.apple.com/assets/elements/badges/download-on-the-app-store.svg" /></a>'
        "</div>"
        '<div style="margin-top: 20px">'
        + icon("https://twitter.com", "x-twitter-brands-solid.png", "Twitter")
        + icon("https://facebook.com", "facebook-brands-solid.png", "Facebook")
        + icon("https://instagram.com", "instagram-brands-solid.png", "Instagram", last=True)
        + "</div></div>"
        '<div style="text-align: center; font-size: 12px; color: #888; padding: 0 20px 20px 20px;">'
        f"<p>{links}</p><p>{escape(t['copyright'].format(year=date.today().year))}</p></div>"
    )


def render(subject: str, language: str, body_html: str, *, notice: str | None = None) -> str:
    """The whole HTML mail: title bar, the message, the signature, the notices and the footer."""
    language = language if language in TEXT else "en"
    return (
        '<!DOCTYPE html><html><head><meta charset="UTF-8" />'
        f"<title>{escape(subject)}</title></head>"
        '<body style="font-family: Calibri, Arial, sans-serif; margin: 0; padding: 0; background-color: #f5f5f5;">'
        '<div style="font-size: 14px; width: 100%; max-width: 600px; margin: 0 auto; background-color: #ffffff; '
        'border: 1px solid #ddd; border-radius: 5px; overflow: hidden;">'
        f"{_header(subject)}"
        f'<div style="padding: 20px">{body_html}{_signature(language)}{_notices(language, notice)}{_footer(language)}'
        "</div></div></body></html>"
    )


def send(
    *,
    subject: str,
    to: str,
    language: str,
    text: str,
    body_html: str,
    notice: str | None = None,
    fail_silently: bool = False,
    inline_images: dict[str, bytes] | None = None,
) -> None:
    """Sends the mail with `text` as the plain version and the branded HTML as the one people see.

    `inline_images` are PNG pictures shown inside the mail: the HTML points at one with `src="cid:<name>"`."""
    message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [to])
    message.attach_alternative(render(subject, language, body_html, notice=notice), "text/html")
    if inline_images:
        message.mixed_subtype = "related"  # the pictures belong to the HTML part
        for name, data in inline_images.items():
            picture = MIMEImage(data, _subtype="png")
            picture.add_header("Content-ID", f"<{name}>")
            picture.add_header("Content-Disposition", "inline", filename=f"{name}.png")
            message.attach(picture)
    message.send(fail_silently=fail_silently)
