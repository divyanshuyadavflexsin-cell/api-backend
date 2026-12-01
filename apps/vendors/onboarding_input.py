# ruff: noqa: E501
"""Reading a vendor application out of a request (storefront Phase 6): pure functions, no database.

Four request shapes arrive and all of them become the same thing: `Sections`, a dict of the columns to write per table.

    business      -> user_business_details        bank   -> user_bank_details
    tax           -> user_tax_details             verify -> account_holder_information

- `parse_web(data, marketplace)`: `vendor-signup-panama-web` / `vendor-signup-india-web` (JSON, forms named
  `businessForm`, `bankDetailsForm`, `taxForm`, `verificationForm` and the India twins).
- `parse_profile(data, marketplace)`: `vendor/save_user_details` and `vendor/india/save_user_details` (the signed-in
  vendor; the forms may be JSON text or objects).

Only what was sent is returned, so saving one step never blanks another. Every value is checked for type and length
(Laravel stored whatever it was given) and never comes back as an exception text. `mobile_verified` is NOT read: only the
one-time code (`accounts.mobile_otp`) may say a phone number is proven; the browser used to say so itself.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from apps.common.storefront import ascii_int, clean_text

from .onboarding_auth import OnboardingError

PANAMA, INDIA = 2, 1  # countries.id of the two marketplaces
_ID = {PANAMA: "Panama", INDIA: "India"}
MAX_TEXT = 255

_MOBILE = re.compile(r"^[0-9]{6,15}$")
_CALLING = re.compile(r"^\+?[0-9]{1,5}$")
_ACCOUNT = re.compile(r"^[A-Za-z0-9 -]{4,34}$")
_IFSC = re.compile(r"^[A-Za-z]{4}0[A-Za-z0-9]{6}$")
_TAX_ID = re.compile(r"^[A-Za-z0-9 -]{5,20}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
IFSC_PATTERN = _IFSC


@dataclass
class Sections:
    business: dict = field(default_factory=dict)
    bank: dict = field(default_factory=dict)
    tax: dict = field(default_factory=dict)
    verify: dict = field(default_factory=dict)
    legal_name: str | None = None
    final: bool = False


# ---- scalar readers ----------------------------------------------------------------------------------------------


def label(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def text(raw, key: str, *, max_len: int = MAX_TEXT, form: str = "") -> str | None:
    """A short text. None (or "") means "nothing", a number is accepted as its text, anything else is refused."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, str | int | float):
        raise OnboardingError(f"{form}{label(key)} is not valid")
    value = clean_text(str(raw)).strip()
    if len(value) > max_len:
        raise OnboardingError(f"{form}{label(key)} is too long")
    return value or None


def _day(raw, key: str, form: str) -> date | None:
    value = text(raw, key, max_len=40, form=form)
    if value is None:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise OnboardingError(f"{form}{label(key)} is not a valid date") from None


def _dict(raw, name: str) -> dict:
    """An object. Laravel's JSON-in-a-form fields arrive as text: decode it. Anything else that is not an object is refused."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise OnboardingError(f"{name} is not valid") from None
    if not isinstance(raw, Mapping):
        raise OnboardingError(f"{name} is not valid")
    return dict(raw)


def _flag(raw) -> bool:
    return raw is True or str(raw).strip().lower() in ("1", "true", "yes")


# ---- field tables: request key -> (column, kind, max length) --------------------------------------------------------

T, MOB, CALL = "text", "mobile", "calling"

BUSINESS_PANAMA = {
    "store_name": ("store_name", T, 255),
    "address": ("address_1", T, 255),
    "district": ("city", T, 255),
    "state": ("state", T, 100),
    "township": ("township", T, 100),
    "neighborhood": ("neighborhood", T, 200),
    "street": ("street", T, 200),
    "business_website": ("business_website", T, 200),
    "calling_code": ("calling_code", CALL, 20),
    "mobile": ("mobile", MOB, 255),
    "lat": ("lat", T, 255),
    "long": ("long", T, 255),
}
BUSINESS_INDIA = {
    "store_name": ("store_name", T, 255),
    "address_1": ("address_1", T, 255),
    "address_2": ("address_2", T, 255),
    "city": ("city", T, 255),
    "state": ("state", T, 100),
    "neighborhood": ("neighborhood", T, 200),
    "business_website": ("business_website", T, 200),
    "calling_code": ("calling_code", CALL, 20),
    "mobile": ("mobile", MOB, 255),
    "pincode": ("pin_code", T, 20),
    "lat": ("lat", T, 255),
    "long": ("long", T, 255),
}
BANK = {
    "user_bank_name": ("user_bank_name", T, 255),
    "account_number": ("account_number", "account", 34),
    "account_type": ("account_type", T, 255),
    "account_holder": ("account_holder", T, 255),
}
BANK_INDIA = {**BANK, "ifsc_code": ("ifsc_code", "ifsc", 11)}
INDIVIDUAL = {
    "fullname": ("fullname", T, 255),
    "citizenship_country": ("citizenship_country", T, 255),
    "national_id_no": ("national_id_no", T, 255),
}
LEGAL_ENTITY = {
    "type_of_beneficial_owner": ("type_of_beneficial_owner", T, 255),
    "organization": ("organization", T, 255),
    "incorporation_country": ("incorporation_country", T, 255),
    "ruc": ("ruc", T, 255),
}
TAX_ADDRESS_PANAMA = {
    "state": ("state", T, 255),
    "district": ("district", T, 255),
    "township": ("township", T, 255),
    "country": ("country", T, 100),
    "neighborhood": ("neighborhood", T, 255),
    "street": ("street", T, 255),
    "address": ("address", T, 255),
    "po_box": ("po_box", T, 255),
    "lat": ("lat", T, 255),
    "long": ("long", T, 255),
}
TAX_ADDRESS_INDIA = {
    "state": ("state", T, 255),
    "city": ("district", T, 255),
    "district": ("district", T, 255),
    "pincode": ("pincode", T, 20),
    "country": ("country", T, 100),
    "neighborhood": ("neighborhood", T, 255),
    "street": ("street", T, 255),
    "address": ("address", T, 255),
    "lat": ("lat", T, 255),
    "long": ("long", T, 255),
}
MAILING_PANAMA = {
    "mailing_state": ("mailing_state", T, 50),
    "mailing_district": ("mailing_district", T, 255),
    "district": ("mailing_district", T, 255),  # the signed-in form calls it just "district"
    "country": ("mailing_country", T, 50),
    "mailing_neighborhood": ("mailing_neighborhood", T, 200),
    "mailing_township": ("mailing_township", T, 200),
    "mailing_street": ("mailing_street", T, 200),
    "mailing_address": ("mailing_address", T, 200),
    "mailing_lat": ("mailing_lat", T, 50),
    "mailing_long": ("mailing_long", T, 50),
    "po_box": ("mailing_po_box", T, 50),
    "region": ("region", T, 255),
}
MAILING_INDIA = {
    "mailing_state": ("mailing_state", T, 50),
    "mailing_city": ("mailing_district", T, 255),
    "mailing_district": ("mailing_district", T, 255),
    "mailing_pincode": ("mailing_pincode", T, 50),
    "country": ("mailing_country", T, 50),
    "mailing_neighborhood": ("mailing_neighborhood", T, 200),
    "mailing_address": ("mailing_address", T, 200),
    "po_box": ("mailing_po_box", T, 50),
    "mailing_lat": ("mailing_lat", T, 50),
    "mailing_long": ("mailing_long", T, 50),
    "state": ("mailing_state", T, 50),  # the signed-in form uses the permanent address's names
    "pincode": ("mailing_pincode", T, 50),
    "street": ("mailing_street", T, 200),
    "address": ("mailing_address", T, 200),
}
VERIFY = {
    "first_name": ("first_name", T, 50),
    "last_name": ("last_name", T, 50),
    "middle_name": ("middle_name", T, 50),
    "identity_type": ("identity_type", T, 200),
    "id_no": ("id_no", T, 50),
    "email": ("email", "email", 50),
    "gender": ("gender", T, 50),
    "calling_code": ("calling_code", CALL, 50),
    "mobile": ("mobile", MOB, 50),
}
VERIFY_ADDRESS = {
    "state": ("state", T, 100),
    "district": ("city", T, 100),
    "city": ("city", T, 100),
    "township": ("township", T, 100),
    "neighborhood": ("neighborhood", T, 100),
    "street": ("street", T, 100),
    "address": ("address", T, 255),
    "pincode": ("pincode", T, 20),
    "country": ("country", T, 50),
}


def pick(data: Mapping, table: dict, form: str) -> dict:
    """The columns of `table` that `data` carries, each checked. Absent keys are absent from the result."""
    out: dict = {}
    for key, (column, kind, max_len) in table.items():
        if key not in data:
            continue
        value = text(data[key], key, max_len=max_len if kind == T else MAX_TEXT, form=form)
        if value is not None:
            if kind == MOB and not _MOBILE.match(value):
                raise OnboardingError(f"{form}Mobile is not valid")
            if kind == CALL and not _CALLING.match(value):
                raise OnboardingError(f"{form}Calling code is not valid")
            if kind == "account":
                if not _ACCOUNT.match(value):
                    raise OnboardingError(f"{form}Account number is not valid")
                value = value.replace(" ", "")
            if kind == "ifsc":
                if not _IFSC.match(value):
                    raise OnboardingError(f"{form}IFSC code is not valid")
                value = value.upper()
            if kind == "email" and not _EMAIL.match(value):
                raise OnboardingError(f"{form}Email is not valid")
        out[column] = value
    return out


# ---- the four forms ----------------------------------------------------------------------------------------------


def _business(data: Mapping, marketplace: int, form: str) -> dict:
    return pick(data, BUSINESS_INDIA if marketplace == INDIA else BUSINESS_PANAMA, form)


def _bank(data: Mapping, marketplace: int, form: str) -> dict:
    result = pick(data, BANK_INDIA if marketplace == INDIA else BANK, form)
    confirm = text(data.get("confirm_account_number"), "confirm_account_number", form=form)
    if confirm is not None and "account_number" in result and confirm.replace(" ", "") != result["account_number"]:
        raise OnboardingError(f"{form}The account numbers do not match")
    return result


def _tax(data: Mapping, marketplace: int, form: str, *, flat_items: bool = False) -> tuple[dict, dict]:
    """(tax columns, extra bank columns). `flat_items`: the signed-in form sends `individual` / `legal_entity` objects."""
    tax: dict = {}
    bank: dict = {}
    payer = text(data.get("tax_payer"), "tax_payer", max_len=20, form=form)
    if payer is not None and payer not in ("individual", "legal_entity"):
        raise OnboardingError(f"{form}Tax payer is not valid")
    if payer:
        tax["tax_payer"] = payer
    if flat_items:
        item = _dict(data.get(payer or "individual"), "Tax detail") if payer else {}
    else:
        items = data.get("item")
        if items not in (None, "") and (not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items)):
            raise OnboardingError(f"{form}Item is not valid")
        item = dict(items[0]) if items else {}
    if payer == "individual":
        tax.update(pick(item, INDIVIDUAL, form))
        tax.update({k: None for k in ("type_of_beneficial_owner", "organization", "incorporation_country", "ruc")})
        if marketplace == INDIA:
            for key, column in (("pan_number", "pan_number"), ("gst_number", "gst_number")):
                value = text(item.get(key), key, max_len=20, form=form)
                if value is not None and not _TAX_ID.match(value):
                    raise OnboardingError(f"{form}{label(key)} is not valid")
                if key in item:
                    bank[column] = value.upper() if value else None
    elif payer == "legal_entity":
        tax.update(pick(item, LEGAL_ENTITY, form))
        tax.update({k: None for k in ("fullname", "citizenship_country", "national_id_no")})
    permanent = _dict(data.get("permanent_address"), "Permanent address")
    tax.update(pick(permanent, TAX_ADDRESS_INDIA if marketplace == INDIA else TAX_ADDRESS_PANAMA, form))
    mailing = _dict(data.get("mailing_address"), "Mailing address")
    same = data.get("mailing_same_as_permanent", mailing.get("mailing_same_as_permanent"))
    if same is not None:
        tax["mailing_same_as_permanent"] = "true" if _flag(same) else "false"
    tax.update(pick(mailing, MAILING_INDIA if marketplace == INDIA else MAILING_PANAMA, form))
    if _flag(same):  # "same as permanent": the mailing columns are a copy of the permanent ones
        for source, target in (
            ("state", "mailing_state"),
            ("district", "mailing_district"),
            ("township", "mailing_township"),
            ("neighborhood", "mailing_neighborhood"),
            ("street", "mailing_street"),
            ("address", "mailing_address"),
            ("pincode", "mailing_pincode"),
            ("country", "mailing_country"),
        ):
            if source in tax:
                tax[target] = tax[source]
    return tax, bank


def _verify(data: Mapping, form: str) -> dict:
    result = pick(data, VERIFY, form)
    for key in ("dob", "id_expiry_date"):
        if key in data:
            result[key] = _day(data[key], key, form)
    if "country" in data:
        result["issuance_country"] = text(data["country"], "country", max_len=100, form=form)
        result["_country_ref"] = result["issuance_country"]  # the service turns it into the country row, if it is one
    result.update(pick(_dict(data.get("permanent_address"), "Permanent address"), VERIFY_ADDRESS, form))
    return result


# ---- the two request shapes --------------------------------------------------------------------------------------


def parse_web(data: Mapping, marketplace: int) -> Sections:
    """`vendor-signup-panama-web` / `vendor-signup-india-web`."""
    india = marketplace == INDIA
    names = ("businessFormIndia", "bankDetailsFormIndia", "taxDetailsFormIndia", "verificationFormIndia")
    if not india:
        names = ("businessForm", "bankDetailsForm", "taxForm", "verificationForm")
    s = Sections(final=_flag(data.get("final_submit")))
    legal = _dict(data.get("LegalNameForm") or data.get("BusinessNameAgreementIndia"), "Legal name")
    s.legal_name = text(legal.get("legal_name"), "legal_name", form="LegalNameForm: ")
    s.business = _business(_dict(data.get(names[0]), "Business form"), marketplace, "BusinessForm: ")
    s.bank = _bank(_dict(data.get(names[1]), "Bank details form"), marketplace, "BankDetailsForm: ")
    s.tax, extra_bank = _tax(_dict(data.get(names[2]), "Tax form"), marketplace, "TaxForm: ")
    s.bank.update(extra_bank)
    s.verify = _verify(_dict(data.get(names[3]), "Verification form"), "VerificationForm: ")
    return s


def parse_profile(data: Mapping, marketplace: int) -> Sections:
    """`vendor/save_user_details` (Panama) and `vendor/india/save_user_details` (India), signed in."""
    s = Sections(final=_flag(data.get("complete_registration")))
    s.legal_name = text(data.get("legal_name"), "legal_name", form="LegalNameForm: ")
    s.business = _business(_dict(data.get("business_detail"), "Business detail"), marketplace, "BusinessForm: ")
    s.bank = _bank(_dict(data.get("bank_detail"), "Bank detail"), marketplace, "BankDetailsForm: ")
    tax_raw = _dict(data.get("tax_detail"), "Tax detail")
    if marketplace == INDIA:  # the India form carries gst / pan next to the addresses, not inside an item
        s.tax, _ = _tax(tax_raw, marketplace, "TaxForm: ")
        for key in ("gst_number", "pan_number"):
            value = text(tax_raw.get(key), key, max_len=20, form="TaxForm: ")
            if value is not None and not _TAX_ID.match(value):
                raise OnboardingError(f"TaxForm: {label(key)} is not valid")
            if key in tax_raw:
                s.bank[key] = value.upper() if value else None
    else:
        s.tax, _ = _tax(tax_raw, marketplace, "TaxForm: ", flat_items=True)
    s.verify = _verify(_dict(data.get("verification_detail"), "Verification detail"), "VerificationForm: ")
    return s


# ---- the sign-up step ----------------------------------------------------------------------------------------


def parse_basic(raw) -> dict:
    """`BasicDetail`: who the applicant is and the password they chose."""
    data = _dict(raw, "Basic detail")
    first = text(data.get("first_name"), "first_name", max_len=50, form="")
    last = text(data.get("last_name"), "last_name", max_len=50, form="")
    email = text(data.get("email"), "email", max_len=255, form="")
    password = data.get("password")
    if not first:
        raise OnboardingError("The first name field is required.")
    if not last:
        raise OnboardingError("The last name field is required.")
    if not email:
        raise OnboardingError("The email field is required.")
    if not _EMAIL.match(email):
        raise OnboardingError("The email must be a valid email address.")
    if not isinstance(password, str) or not password:
        raise OnboardingError("The password field is required.")
    if len(password) < 8:
        raise OnboardingError("The password must be at least 8 characters.")
    if len(password) > 128 or clean_text(password) != password:
        raise OnboardingError("The password is not valid.")
    confirm = data.get("password_confirmation")
    if confirm is not None and confirm != password:
        raise OnboardingError("The password confirmation does not match.")
    return {
        "first_name": first,
        "last_name": last,
        "email": email.lower(),
        "password": password,
        "device_type": text(data.get("device_type"), "device_type", max_len=50) or "website",
        "device_token": text(data.get("device_token"), "device_token", max_len=2000),
    }


def parse_vendor_signup(data: Mapping) -> tuple[dict, Sections, int]:
    """`vendor/signup`: the one-call sign-up of the vendor app. Returns (basic, the forms it carries, marketplace).

    Laravel demanded every field below, created a live account with them and fixed the country to India whatever
    `country_id` said; here the country is the one sent (India or Panama) and the account starts as an application."""
    marketplace = ascii_int(data.get("country_id")) or INDIA
    if marketplace not in (INDIA, PANAMA):
        raise OnboardingError("The selected country id is invalid.")
    basic = parse_basic({**data, "password_confirmation": data.get("password_confirmation", data.get("password"))})
    mobile = text(data.get("mobile"), "mobile", max_len=255)
    if not mobile:
        raise OnboardingError("The mobile field is required.")
    for name in ("business_name", "store_name", "pin_code", "city"):
        if not text(data.get(name), name):
            raise OnboardingError(f"The {label(name).lower()} field is required.")
    for name in (
        "user_bank_name",
        "account_number",
        "account_type",
        "account_holder",
        "ifsc_code",
        "gst_number",
        "pan_number",
    ):
        if not text(data.get(name), name):
            raise OnboardingError(f"The {label(name).lower()} field is required.")
    confirm = data.get("account_number_confirmation", data.get("confirm_account_number"))
    if confirm is None or str(confirm).replace(" ", "") != str(data.get("account_number")).replace(" ", ""):
        raise OnboardingError("The account number confirmation does not match.")
    sections = Sections(legal_name=text(data.get("business_name"), "business_name", form="BusinessForm: "))
    sections.business = pick(
        data,
        {
            "store_name": ("store_name", T, 255),
            "address_1": ("address_1", T, 255),
            "address_2": ("address_2", T, 255),
            "city": ("city", T, 255),
            "pin_code": ("pin_code", T, 20),
            "mobile": ("mobile", MOB, 255),
        },
        "BusinessForm: ",
    )
    sections.bank = _bank(data, INDIA, "BankDetailsForm: ")
    for key in ("gst_number", "pan_number"):
        value = text(data.get(key), key, max_len=20, form="TaxForm: ")
        if value is not None and not _TAX_ID.match(value):
            raise OnboardingError(f"TaxForm: {label(key)} is not valid")
        sections.bank[key] = value.upper() if value else None
    return basic, sections, marketplace
