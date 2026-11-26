"""What the staff and sub admin forms send in common: a person with a name, a photo, an email, a role and a birthday."""

from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

GENDERS = ("male", "female", "Non - binary / third gender", "other", "prefer not to say")


class PersonInputError(ValueError):
    """A refusal with a message that is safe to show."""


def text_of(data: dict, key: str, limit: int = 255) -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if len(value) > limit:
        raise PersonInputError(f"The {key.replace('_', ' ')} may not be greater than {limit} characters.")
    return value


def parse_person_input(data: dict, *, draft: bool) -> dict:
    email = text_of(data, "email").lower()
    if not email:
        raise PersonInputError("The email field is required.")
    try:
        validate_email(email)
    except ValidationError:
        raise PersonInputError("The email must be a valid email address.") from None

    role = data.get("employee_position")
    role = str(role).split(",")[0].strip() if role not in (None, "") else ""  # one role (old data held a list)
    if role and not role.isdigit():
        raise PersonInputError("The role is not valid.")
    gender = text_of(data, "gender")
    if gender and gender not in GENDERS:
        raise PersonInputError("The gender is not valid.")
    dob = text_of(data, "dob", 10)
    born = None
    if dob:
        try:
            born = date.fromisoformat(dob)
        except ValueError:
            raise PersonInputError("The dob does not match the format Y-m-d.") from None
        if born >= date.today():
            raise PersonInputError("The dob must be a date before today.")
    status = data.get("status")
    parsed = {
        "email": email,
        "first_name": text_of(data, "first_name"),
        "last_name": text_of(data, "last_name"),
        "image_name": text_of(data, "image_name"),
        "dir_name": text_of(data, "dir_name"),
        "calling_code": text_of(data, "calling_code", 20),
        "mobile": text_of(data, "mobile", 30),
        "employee_position": int(role) if role else None,
        "employee_position_name": text_of(data, "employee_position_name"),
        "dob": born,
        "gender": gender,
        "active": str(status).lower() not in ("0", "false", "none", "no") if status not in (None, "") else True,
        "from_language": text_of(data, "from_language", 5) or "en",
    }
    if not draft:
        for key, label in (
            ("first_name", "first name"),
            ("last_name", "last name"),
            ("image_name", "image name"),
            ("mobile", "mobile"),
            ("employee_position", "employee position"),
            ("dob", "dob"),
            ("gender", "gender"),
        ):
            if not parsed[key]:
                raise PersonInputError(f"The {label} field is required.")
    return parsed
