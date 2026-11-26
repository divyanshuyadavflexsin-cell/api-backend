"""Reading and checking what the store form sends (Laravel `CreateStore`, `SaveInDraft`, `updateStore`).

Laravel's three entry points repeated one list of rules and demanded fields the India form does not have (state,
latitude, bank state), so an India store could not be published. The rules here depend on the country, and a draft
only needs what ties it to its uploads."""

import json
import re
from datetime import time

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

PANAMA = 2
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")

# What a published store must have, by country: (field, label). These are the fields the old forms marked required.
_COMMON = (("store_name", "store name"), ("email", "email"), ("mobile", "mobile"), ("city", "city"))
_BANK = (
    ("bank_name", "bank name"),
    ("account_holder_name", "account holder name"),
    ("account_number", "account number"),
    ("account_type", "account type"),
)
REQUIRED = {
    PANAMA: (
        *_COMMON,
        ("ruc", "ruc"),
        ("website", "website"),
        ("address_line_1", "store pin location"),
        ("latitude", "map pin location"),
        ("longitude", "map pin location"),
        ("state_id", "state"),
        ("township", "township"),
        ("neighborhood", "neighborhood"),
        ("address_1", "address line 1"),
        ("address_2", "address line 2"),
        *_BANK,
        ("bank_address_1", "bank address line 1"),
        ("bank_address_2", "bank address line 2"),
        ("bank_city", "bank city"),
        ("bank_state_id", "bank state"),
        ("bank_township", "bank township"),
        ("bank_neighborhood", "bank neighborhood"),
    ),
}
# India (and any other country): no map, but a registration id, a full address and the bank's address
REQUIRED_DEFAULT = (
    *_COMMON,
    ("ruc", "ruc"),
    ("website", "website"),
    ("store_reg_id", "store registration id"),
    ("state_id", "state"),
    ("address_1", "address line 1"),
    ("address_2", "address line 2"),
    *_BANK,
    ("bank_address_1", "bank address line 1"),
    ("bank_city", "bank city"),
    ("bank_state_id", "bank state"),
)
MIN_PHONE_DIGITS = {PANAMA: 7}  # India's form asked for 10, Panama's for 7
DEFAULT_MIN_PHONE_DIGITS = 10


class StoreInputError(ValueError):
    """A refusal with a message that is safe to show."""


def _text(data: dict, key: str, limit: int = 255) -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if len(value) > limit:
        raise StoreInputError(f"The {key.replace('_', ' ')} may not be greater than {limit} characters.")
    return value


def _number(data: dict, key: str) -> int | None:
    value = data.get(key)
    if value in (None, ""):
        return None
    if not str(value).isdigit():
        raise StoreInputError(f"The {key.replace('_', ' ')} must be a number.")
    return int(value)


def _coordinate(data: dict, key: str) -> str:
    value = _text(data, key, 50)
    try:
        float(value or 0)
    except ValueError:
        raise StoreInputError(f"The {key.replace('_', ' ')} must be a number.") from None
    return value


def _hours(raw) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise StoreInputError("The open hours field must be valid.") from None
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise StoreInputError("The open hours field must be valid.")
    out, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise StoreInputError("The open hours field must be valid.")
        day = next((d for d in DAYS if d.lower() == str(entry.get("day", "")).strip().lower()), None)
        if day is None or day in seen:
            raise StoreInputError("Each day of the open hours must be a different day of the week.")
        seen.add(day)
        status = str(entry.get("status") or "close").strip().lower()
        if status not in ("open", "close"):
            raise StoreInputError(f"The status of {day} must be open or close.")
        opens, closes = (_clock(entry.get(k), day) for k in ("from", "to"))
        if status == "open" and opens and closes and closes <= opens:
            raise StoreInputError(f"{day} must close after it opens.")
        out.append({"day": day, "status": status, "from": opens, "to": closes})
    return out


def _clock(value, day: str) -> time | None:
    if value in (None, ""):
        return None
    match = _TIME.match(str(value).strip())
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise StoreInputError(f"The time of {day} must look like 09:30.")
    return time(int(match.group(1)), int(match.group(2)))


def _ids(raw) -> list[int]:
    if raw in (None, ""):
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(str(i).strip().isdigit() for i in raw):
        raise StoreInputError("The staff field must be a list of ids.")
    return list(dict.fromkeys(int(str(i).strip()) for i in raw))


def _images(data: dict) -> list[dict] | None:
    """The store pictures: a list of names with one folder, or of {image_name, dir_name}. None means 'not sent'."""
    raw = data.get("image_name")
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 5:
        raise StoreInputError("A store can have up to 5 pictures.")
    folder = _text(data, "dir_name") or "store_documents"
    out = []
    for item in raw:
        name, where = (
            (item.get("image_name"), item.get("dir_name") or folder) if isinstance(item, dict) else (item, folder)
        )
        if not isinstance(name, str) or not name.strip() or "/" in name or "\\" in name:
            raise StoreInputError("A store picture name is not valid.")
        out.append({"image_name": name.strip(), "dir_name": str(where)})
    return out


def parse_store_input(data: dict, *, country_id: int, draft: bool) -> dict:
    email = _text(data, "email")
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise StoreInputError("The email must be a valid email address.") from None
    parsed = {
        "increment_id": _text(data, "increment_id", 50),
        "from_language": _text(data, "from_language", 5) or "en",
        "store_name": _text(data, "store_name"),
        "ruc": _text(data, "ruc"),
        "store_reg_id": _text(data, "store_reg_id"),
        "email": email,
        "website": _text(data, "website"),
        "calling_code": _text(data, "calling_code", 20),
        "mobile": _text(data, "mobile", 30),
        "latitude": _coordinate(data, "latitude"),
        "longitude": _coordinate(data, "longitude"),
        "state_id": _number(data, "state_id"),
        "address_line_1": _text(data, "address_line_1", 1000),
        "address_1": _text(data, "address_1"),
        "address_2": _text(data, "address_2"),
        "city": _text(data, "city"),
        "township": _text(data, "township"),
        "neighborhood": _text(data, "neighborhood"),
        "store_logo": _text(data, "store_logo"),
        "open_hours": _hours(data.get("open_hours")),
        "staff_sent": data.get("staff_id") is not None,  # sent (even empty) replaces the staff; absent leaves it
        "staff_ids": _ids(data.get("staff_id")),
        "images": _images(data),
        "bank_country_id": _number(data, "bank_country_id"),
        "bank_state_id": _number(data, "bank_state_id"),
        "bank_name": _text(data, "bank_name"),
        "account_holder_name": _text(data, "account_holder_name"),
        "account_number": _text(data, "account_number", 100),
        "account_type": _text(data, "account_type", 100),
        "aba_number": _text(data, "aba_number", 100),
        "bank_address_1": _text(data, "bank_address_1"),
        "bank_address_2": _text(data, "bank_address_2"),
        "bank_city": _text(data, "bank_city"),
        "bank_township": _text(data, "bank_township"),
        "bank_neighborhood": _text(data, "bank_neighborhood"),
        "bank_latitude": _coordinate(data, "bank_latitude"),
        "bank_longitude": _coordinate(data, "bank_longitude"),
    }
    if not parsed["increment_id"]:
        raise StoreInputError("The increment id field is required.")
    if not draft:
        for key, label in REQUIRED.get(country_id, REQUIRED_DEFAULT):
            if not parsed[key]:
                raise StoreInputError(f"The {label} field is required.")
        if len(re.sub(r"\D", "", parsed["mobile"])) < MIN_PHONE_DIGITS.get(country_id, DEFAULT_MIN_PHONE_DIGITS):
            raise StoreInputError("The mobile number is too short.")
        if not parsed["open_hours"]:
            raise StoreInputError("The open hours field is required.")
    return parsed
