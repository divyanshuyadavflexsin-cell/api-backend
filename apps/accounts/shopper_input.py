# ruff: noqa: E501
"""What the storefront forms send (Laravel `user_signup`, `edit_profile`, `AddAddress`, `AddSelfPickupAddress`).

Messages keep Laravel's wording (the app shows them as they come) and are given in English or Spanish. Every reader
refuses instead of guessing: a value of the wrong type is a validation message, never an exception.
"""

import json
import re
from datetime import date, time

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from apps.common.messages import invalid, required
from apps.common.storefront import clean_text

from .person_input import GENDERS, PersonInputError

MIN_PASSWORD = 8
MAX_PASSWORD = 128  # hashing a megabyte password is a cheap way to burn CPU
_CALLING_CODE = re.compile(r"^\+?[0-9]{1,4}$")
_MOBILE = re.compile(r"^[0-9]{8,12}$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")
_DAYS = 14


class InputError(PersonInputError):
    """A refusal with a message that is safe to show (already in the shopper's language)."""


def _text(data, key: str, label: str, language: str, *, limit: int = 255, need: bool = True) -> str:
    raw = data.get(key)
    if raw is not None and not isinstance(raw, str | int | float) or isinstance(raw, bool):
        raise InputError(invalid(label, "must be a string.", "debe ser una cadena de texto.", language))
    text = "" if raw is None else clean_text(str(raw)).strip()  # no NUL byte or lone surrogate reaches the database
    if need and not text:
        raise InputError(required(label, language))
    if len(text) > limit:
        raise InputError(
            invalid(
                label, f"may not be greater than {limit} characters.", f"no debe superar {limit} caracteres.", language
            )
        )
    return text


def _email(data, language: str, *, key: str = "email", label: str = "email", limit: int = 255) -> str:
    email = _text(data, key, label, language, limit=limit).lower()
    try:
        validate_email(email)
    except ValidationError:
        raise InputError(
            invalid(label, "must be a valid email address.", "debe ser una dirección de correo válida.", language)
        ) from None
    return email


def _mobile(data, language: str, *, key: str = "mobile") -> str:
    mobile = _text(data, key, "mobile", language, limit=30)
    if not mobile.isascii() or not mobile.isdigit():
        raise InputError(invalid("mobile", "must be a number.", "debe ser un número.", language))
    if not _MOBILE.match(mobile):
        raise InputError(
            invalid("mobile", "must be between 8 and 12 digits.", "debe tener entre 8 y 12 dígitos.", language)
        )
    return mobile


def _calling_code(data, language: str) -> str:
    code = _text(data, "calling_code", "calling code", language, limit=10)
    if not _CALLING_CODE.match(code):
        raise InputError(invalid("calling code", "is not valid.", "no es válido.", language))
    return code


def _dob(data, language: str, *, need: bool = True) -> date | None:
    raw = _text(data, "dob", "dob", language, limit=10, need=need)
    if not raw:
        return None
    try:
        born = date.fromisoformat(raw)
    except ValueError:
        raise InputError(invalid("dob", "is not a valid date.", "no es una fecha válida.", language)) from None
    if born >= date.today() or born.year < 1900:
        raise InputError(invalid("dob", "must be a date before today.", "debe ser una fecha anterior a hoy.", language))
    return born


def _gender(data, language: str, *, need: bool = True) -> str:
    gender = _text(data, "gender", "gender", language, limit=40, need=need)
    if gender and gender not in GENDERS:
        raise InputError(invalid("gender", "is invalid.", "no es válido.", language))
    return gender


def parse_signup(data, language: str) -> dict:
    """Laravel rules, in Laravel's order: names, email, password (confirmed, min 8), gender, calling code, mobile, dob."""
    first = _text(data, "first_name", "first name", language)
    last = _text(data, "last_name", "last name", language)
    email = _email(data, language)
    password = data.get("password")
    if not isinstance(password, str) or not password:
        raise InputError(required("password", language))
    if clean_text(password) != password:  # a NUL byte or lone surrogate cannot be hashed: refused, never altered
        raise InputError(invalid("password", "is not valid.", "no es válido.", language))
    if password != data.get("password_confirmation"):
        raise InputError(
            invalid("password", "confirmation does not match.", "La confirmación no coincide.", language)
            if language == "en"
            else "La confirmación de contraseña no coincide."
        )
    if len(password) < MIN_PASSWORD:
        raise InputError(
            invalid(
                "password",
                f"must be at least {MIN_PASSWORD} characters.",
                f"debe tener al menos {MIN_PASSWORD} caracteres.",
                language,
            )
        )
    if len(password) > MAX_PASSWORD:
        raise InputError(
            invalid(
                "password",
                f"may not be greater than {MAX_PASSWORD} characters.",
                f"no debe superar {MAX_PASSWORD} caracteres.",
                language,
            )
        )
    return {
        "first_name": first,
        "last_name": last,
        "email": email,
        "password": password,
        "gender": _gender(data, language),
        "calling_code": _calling_code(data, language),
        "mobile": _mobile(data, language),
        "dob": _dob(data, language),
    }


def parse_phone(data, language: str) -> tuple[str, str]:
    """`calling_code` + `mobile`, as the profile and sign-up screens send them to the OTP calls."""
    return _calling_code(data, language), _mobile(data, language)


def parse_profile(data, language: str) -> dict:
    """The profile form: names are required; `dob` and `gender` are optional and keep their old value when empty."""
    return {
        "first_name": _text(data, "first_name", "first name", language),
        "last_name": _text(data, "last_name", "last name", language),
        "dob": _dob(data, language, need=False),
        "gender": _gender(data, language, need=False),
    }


def parse_email_only(data, language: str) -> str:
    return _email(data, language)


# ---- addresses --------------------------------------------------------------------------------------------------


def _float(data, key: str, label: str, language: str, low: float, high: float) -> float | None:
    raw = data.get(key)
    if raw in (None, ""):
        return None
    try:
        number = float(str(raw).strip())
    except ValueError:
        raise InputError(invalid(label, "must be a number.", "debe ser un número.", language)) from None
    if not low <= number <= high:  # also rejects nan and inf
        raise InputError(invalid(label, "is out of range.", "está fuera de rango.", language))
    return number


def _id(data, key: str, label: str, language: str) -> int | None:
    raw = data.get(key)
    if raw in (None, ""):
        return None
    text = str(raw).strip()
    if not (text.isascii() and text.isdigit()) or len(text) > 9:
        raise InputError(invalid(label, "must be an integer.", "debe ser un número entero.", language))
    return int(text)


def _clock(raw, language: str) -> time | None:
    if raw in (None, ""):
        return None
    match = _TIME.match(str(raw).strip())
    if not match:
        raise InputError(
            invalid("availablity", "has a time that is not valid.", "tiene una hora que no es válida.", language)
        )
    return time(int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


def parse_availability(raw, language: str) -> list[dict]:
    """The opening days of an address: a JSON string or a list of {day, opening_time, closing_time, status}."""
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, RecursionError):
        items = None
    if not isinstance(items, list):
        raise InputError(invalid("availablity", "is not valid.", "no es válido.", language))
    if len(items) > _DAYS:
        raise InputError(
            invalid(
                "availablity",
                f"may not have more than {_DAYS} items.",
                f"no puede tener más de {_DAYS} elementos.",
                language,
            )
        )
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise InputError(invalid("availablity", "is not valid.", "no es válido.", language))
        status = str(item.get("status")).strip().lower()
        out.append(
            {
                "day": _text(item, "day", "availablity", language, limit=20, need=False) or None,
                "opening_time": _clock(item.get("opening_time"), language),
                "closing_time": _clock(item.get("closing_time"), language),
                "status": "true" if status in ("true", "1", "open", "yes") else "false",
            }
        )
    return out


def parse_address(data, language: str, *, updating: bool, header_country: int) -> dict:
    """Create: landmark optional. Update: landmark required (as Laravel). Township is kept for Panama (country 2) only."""
    full_name = _text(data, "full_name", "full name", language)
    landmark = _text(data, "landmark", "landmark", language, need=updating)
    city = _text(data, "city", "city", language)
    zip_code = _text(data, "zip_code", "zip code", language, limit=20)
    mobile = _text(data, "mobile", "mobile", language, limit=30)
    if not re.match(r"^[0-9 +()-]{6,30}$", mobile):
        raise InputError(invalid("mobile", "is not valid.", "no es válido.", language))
    if data.get("availablity") in (None, "", []):
        raise InputError(required("availablity", language))
    availability = parse_availability(data["availablity"], language)
    country = _id(data, "country_id", "country id", language) or header_country
    calling = _text(data, "calling_code", "calling code", language, limit=10, need=False)
    if calling and not _CALLING_CODE.match(calling):
        raise InputError(invalid("calling code", "is not valid.", "no es válido.", language))
    return {
        "full_name": full_name,
        "landmark": landmark or None,
        "city": city,
        "zip_code": zip_code,
        "mobile": mobile,
        "availability": availability,
        "country_id": country,
        "calling_code": calling or None,
        "address": _text(data, "address", "address", language, need=False) or None,
        "address_1": _text(data, "address_1", "address 1", language, need=False) or None,
        "neighborhood": _text(data, "neighbourhood", "neighbourhood", language, need=False) or None,
        "township": (_text(data, "township", "township", language, need=False) if country == 2 else ""),
        "state_id": _id(data, "state_id", "state id", language),
        "state_name": _text(data, "state_name", "state name", language, limit=30, need=False) or None,
        "lat": _float(data, "lat", "lat", language, -90, 90),
        "lng": _float(data, "lng", "lng", language, -180, 180),
    }


def parse_self_pickup(data, language: str) -> dict:
    """The person who will collect an order in the store (Laravel `AddSelfPickupAddress`)."""
    pickup_date = _text(data, "pickup_date", "pickup date", language, limit=10)
    try:
        day = date.fromisoformat(pickup_date)
    except ValueError:
        raise InputError(invalid("pickup date", "is not a valid date.", "no es una fecha válida.", language)) from None
    start, end = (
        _clock(_text(data, "pickup_from", "pickup from", language, limit=8), language),
        _clock(_text(data, "pickup_to", "pickup to", language, limit=8), language),
    )
    phone = _text(data, "phone_number", "phone number", language, limit=20)
    if not re.match(r"^[0-9 +()-]{6,20}$", phone):
        raise InputError(invalid("phone number", "is not valid.", "no es válido.", language))
    code = _text(data, "calling_code", "calling code", language, limit=10)
    if not _CALLING_CODE.match(code):
        raise InputError(invalid("calling code", "is not valid.", "no es válido.", language))
    return {
        "receiver": _text(data, "receiver", "receiver", language, limit=100),
        "identification_no": _text(data, "identification_no", "identification no", language, limit=100),
        "receiver_email": _email(data, language, key="receiver_email", label="receiver email", limit=100),
        "pickup_date": day,
        "pickup_from": start,
        "pickup_to": end,
        "calling_code": code,
        "phone_number": phone,
    }
