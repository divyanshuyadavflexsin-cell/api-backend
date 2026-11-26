"""What the customer edit form sends (Laravel `UserController@EditUser`)."""

from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .person_input import PersonInputError, text_of

GENDERS = ("male", "female", "Non - binary / third gender", "other", "prefer not to say")


def parse_customer_input(data: dict) -> dict:
    first, last = text_of(data, "first_name"), text_of(data, "last_name")
    if not first:
        raise PersonInputError("The first name field is required.")
    if not last:
        raise PersonInputError("The last name field is required.")
    mobile = text_of(data, "mobile", 30)
    if not mobile:
        raise PersonInputError("The mobile field is required.")
    if not mobile.isdigit() or not 8 <= len(mobile) <= 12:
        raise PersonInputError("The mobile must be between 8 and 12 digits.")
    gender = text_of(data, "gender")
    if gender and gender not in GENDERS:
        raise PersonInputError("The gender is not valid.")
    dob = text_of(data, "dob", 10)
    born = None
    if not dob:
        raise PersonInputError("The dob field is required.")
    try:
        born = date.fromisoformat(dob)
    except ValueError:
        raise PersonInputError("The dob does not match the format Y-m-d.") from None
    if born >= date.today():
        raise PersonInputError("The dob must be a date before today.")
    email = text_of(data, "email").lower()
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise PersonInputError("The email must be a valid email address.") from None
    status = str(data.get("status", "")).lower()
    if status in ("", "none"):
        raise PersonInputError("The status field is required.")
    state_id = data.get("state_id")
    if state_id not in (None, "") and not str(state_id).isdigit():
        raise PersonInputError("The state id must be a number.")
    return {
        "first_name": first,
        "last_name": last,
        "email": email,
        "mobile": mobile,
        "calling_code": text_of(data, "calling_code", 20),
        "gender": gender,
        "dob": born,
        "active": status not in ("0", "false", "inactive", "no"),
        "image_name": text_of(data, "image_name"),
        "dir_name": text_of(data, "dir_name"),
        "address": {
            key: text_of(data, key, 255 if key not in ("zip_code",) else 20)
            for key in ("address", "address_1", "landmark", "neighborhood", "city", "township", "zip_code")
        }
        | {"state_id": int(state_id) if state_id not in (None, "") else None},
    }
