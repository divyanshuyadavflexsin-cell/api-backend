"""A person changes their own name and picture (the old admin's Account Settings, Profile).

The old admin only saved this for staff: for everyone else it said "Profile updated successfully" and saved nothing,
and a vendor's picture went to an endpoint that did not exist. Here every kind of panel user can change their own
picture, everyone but a vendor can change their own name (a vendor's name comes from their legal details and stays
as it is), and nobody can change anyone else's: the person is always the signed-in user."""

import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.catalog.translation import Translator, get_translator, safe_translate

from .models import StaffMember, Subadmin, User
from .people import PersonError, languages

NAME_LIMIT = 255
_SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")


class ProfileError(PersonError):
    """A refusal with a message that is safe to show."""


def _text(data: dict, key: str, label: str) -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if len(value) > NAME_LIMIT:
        raise ProfileError(f"The {label} may not be greater than {NAME_LIMIT} characters.")
    return value


def parse_profile_input(data: dict) -> dict:
    """What the form sends: first_name, last_name and the picture (image_name and dir_name from upload/image)."""
    image_name, dir_name = _text(data, "image_name", "image name"), _text(data, "dir_name", "directory name")
    if image_name:
        allowed_dirs = {settings.UPLOAD_DIR_NAME, "store_documents"}
        if not _SAFE_FILE.match(image_name) or dir_name not in allowed_dirs:
            raise ProfileError("The picture is not valid.")  # never a path or a link to somewhere else
    else:
        dir_name = ""
    return {
        "first_name": _text(data, "first_name", "first name"),
        "last_name": _text(data, "last_name", "last name"),
        "image_name": image_name,
        "dir_name": dir_name,
        "from_language": _text(data, "from_language", "language") or "en",
    }


@transaction.atomic
def update_own_profile(user: User, data: dict, translator: Translator | None = None) -> dict:
    """Save the signed-in user's own name and picture. Returns what the admin keeps in its session."""
    translator = translator or get_translator()
    first, last = data["first_name"], data["last_name"]
    if user.user_type == "vendor":
        # the legal name is theirs by their application, not by this form: only a picture can change here
        if (first and first != (user.first_name or "")) or (last and last != (user.last_name or "")):
            raise ProfileError("A vendor's name cannot be changed here.")
        first, last = user.first_name or "", user.last_name or ""
    elif not first:
        raise ProfileError("The first name field is required.")
    elif not last:
        raise ProfileError("The last name field is required.")

    now = timezone.now()
    user.first_name, user.last_name = first, last
    user.image_name, user.dir_name = data["image_name"] or None, data["dir_name"] or None
    user.updated_at = now
    user.save(update_fields=["first_name", "last_name", "image_name", "dir_name", "updated_at"])

    if user.user_type in ("staff", "sub_admin"):
        rows = StaffMember if user.user_type == "staff" else Subadmin
        for code, language in languages().items():

            def tr(text: str, code=code) -> str:
                return safe_translate(text, data["from_language"], code, translator) if text else text

            rows.objects.filter(user=user, language=language, is_deleted=False).update(
                first_name=tr(first),
                last_name=tr(last),
                image_name=data["image_name"] or None,
                dir_name=data["dir_name"] or None,
                updated_at=now,
            )
    return {
        "first_name": first,
        "last_name": last,
        "image_name": data["image_name"] or None,
        "dir_name": data["dir_name"] or None,
    }
