"""Sending a custom mail to vendors from the admin (Laravel `ApiController@sendCustomMail`).

Laravel's "broadcast" went to EVERY row of the users table (admins, customers, switched off and deleted accounts, every
country) while the recipient list offered only approved vendors of the country; the placeholder values (a first name
with markup in it) were put into the HTML as they were; and one wrong user id sent nothing and said so only after the
first mail. Here the recipients are always the ones the list offers, the values are escaped, and the answer says how
many mails were sent and how many failed."""

import html
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db.models import QuerySet

from apps.accounts.models import User
from apps.common.html import clean_html, has_content, plain_text
from apps.vendors.models import UserBusinessDetail

logger = logging.getLogger(__name__)

MAX_RECIPIENTS = 500  # one request sends them all; bigger sends need the background queue of the deployment
BRAND = "Pantheia"


class SendError(ValueError):
    """A refusal with a message that is safe to show."""


def audience(country_id: int) -> QuerySet:
    """Who may be mailed: approved (status 2) accounts of the country that are not admins and not deleted. This is
    exactly the list the Custom Mails screen offers."""
    return User.objects.filter(is_deleted=False, status=2, country_id=country_id).exclude(user_type="admin")


def recipient_options(country_id: int) -> list[dict]:
    rows = audience(country_id).order_by("first_name", "id").values("id", "first_name", "last_name", "email")
    return list(rows)


def _values(user: User) -> dict[str, str]:
    business = UserBusinessDetail.objects.filter(user=user, is_deleted=False).order_by("-id").first()
    return {
        "[first_name]": user.first_name or "",
        "[last_name]": user.last_name or "",
        "[email]": user.email or "",
        "[business_name]": (business.business_name if business else "") or "",
        "[store_name]": (business.store_name if business else "") or "",
        "[mobile]": (business.mobile if business else "") or "",
    }


def fill(text: str, user: User) -> str:
    """The placeholders of a body replaced with the user's values, escaped so a value can never add markup."""
    for key, value in _values(user).items():
        text = text.replace(key, html.escape(value))
    return text


def _page(body: str, footer: str) -> str:
    return (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:640px;margin:0 auto">'
        f'<div style="background:#1e3a5f;color:#fff;padding:16px 20px;font-size:20px">{BRAND}</div>'
        f'<div style="padding:20px">{body}<div style="margin-top:24px">{footer}</div></div></div>'
    )


def _recipients(country_id: int, broadcast: bool, user_ids) -> list[User]:
    users = audience(country_id)
    if not broadcast:
        ids = [int(i) for i in str(user_ids or "").split(",") if i.strip().isdigit()]
        if not ids:
            raise SendError("The user ids field is required when not sending to everyone.")
        users = users.filter(pk__in=ids)
    found = list(users.order_by("id"))
    if not found:
        raise SendError("No users found.")
    if len(found) > MAX_RECIPIENTS:
        raise SendError(f"A mail can be sent to at most {MAX_RECIPIENTS} people at a time (this one has {len(found)}).")
    return found


def send_custom_mail(*, country_id: int, subject, body, footer, broadcast: bool, user_ids) -> dict:
    subject = str(subject or "").strip()
    if not subject:
        raise SendError("The subject field is required.")
    if len(subject) > 255:
        raise SendError("The subject may not be greater than 255 characters.")
    if not has_content(body):
        raise SendError("The body field is required.")
    if not has_content(footer):
        raise SendError("The footer field is required.")
    body, footer = clean_html(body), clean_html(footer)
    users = _recipients(country_id, broadcast, user_ids)

    sent = failed = 0
    connection = get_connection()  # one connection for all of them
    for user in users:
        personal_body, personal_footer = fill(body, user), fill(footer, user)
        message = EmailMultiAlternatives(
            f"{subject} | {BRAND}",
            f"{plain_text(personal_body)}\n\n{plain_text(personal_footer)}",
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            connection=connection,
        )
        message.attach_alternative(_page(personal_body, personal_footer), "text/html")
        try:
            message.send()
            sent += 1
        except Exception:
            failed += 1
            logger.exception("Custom mail to user %s failed", user.pk)
    return {"sent": sent, "failed": failed}
