"""The fields a mail can hold ([first_name] and the rest): the list the "Placeholder Field" select of the mail forms
shows. They are the ones `send_services._values` fills in when a mail is sent."""

from django.utils import timezone

from .models import MailPlaceholder

DEFAULTS = [
    ("First Name", "[first_name]"),
    ("Last Name", "[last_name]"),
    ("Email", "[email]"),
    ("Company Name", "[business_name]"),
    ("Store Name", "[store_name]"),
    ("Company Contact Information", "[mobile]"),
]


def add_defaults() -> int:
    """Add the ones that are missing and return how many were added. A field already there (the Laravel data has them)
    is left as it is, so it is safe to run again."""
    now = timezone.now()
    added = 0
    for title, placeholder in DEFAULTS:
        if not MailPlaceholder.objects.filter(placeholder=placeholder).exists():
            MailPlaceholder.objects.create(
                title=title, placeholder=placeholder, category="User", created_at=now, updated_at=now
            )
            added += 1
    return added
