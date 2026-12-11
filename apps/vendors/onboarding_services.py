# ruff: noqa: E501
"""Starting, saving and submitting a vendor application (storefront Phase 6).

Laravel sources: `VendorController@vendor_signup_panama_web`, `vendor_signup_india_web`, `save_user_details`,
`save_india_user_details`, `verifyVendorLegalName` and `UserController@VerifyIfsc`. What changed, and why:

- An existing e-mail address can no longer be "signed up again" to take the account over. A new address makes a new
  applicant; the address of an unsubmitted applicant can be resumed only with that applicant's password (counted like
  a login, so it cannot be guessed); any other address is "already taken".
- `user_type`, `permission` and the account `status` come from the server, never from the request (the signed-in form
  let a vendor name their own user type and permissions).
- Every save is a patch of the parts that were sent, inside one transaction, and only while the application is a draft
  or an administrator has asked for corrections.
- "Mobile verified" is what the one-time code proved, not what the browser says. Submitting needs it.
- Submitting checks the application AS STORED (Laravel checked only the last request), once, and closes it for edits.
"""

import logging
from datetime import datetime

import requests
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User, UserDevice
from apps.common.attempts import bump, count
from apps.common.storefront import ascii_int
from apps.locations.models import Country

from . import vendor_mail
from .models import AccountHolderInformation, UserBankDetail, UserBusinessDetail, UserDocument, UserTaxDetail
from .onboarding_auth import OnboardingError, ensure_editable
from .onboarding_input import IFSC_PATTERN, INDIA, PANAMA, Sections

logger = logging.getLogger(__name__)

EMAIL_TAKEN = "The email has already been taken."
TOO_MANY = "Too many attempts. Please try again later."
MAX_RESUME_FAILURES = 10
RESUME_LOCK_SECONDS = 15 * 60
MAX_STARTS_PER_HOUR = 20  # new applications from one address
REQUIRE_DOCUMENTS = True  # at least one identity paper must be uploaded before the application is submitted

IFSC_LOOKUP = "https://ifsc.razorpay.com/"
IFSC_TIMEOUT_SECONDS = 5


# ---- starting an application ---------------------------------------------------------------------------------------


def _resume_keys(email: str, ip: str) -> tuple[str, str]:
    return f"vendor-resume:{email}:{ip}", f"vendor-resume-total:{email}"


def start(basic: dict, *, marketplace: int, ip: str) -> User:
    """The applicant of this e-mail address: a new one, or the unsubmitted one this password belongs to."""
    if marketplace not in (INDIA, PANAMA) or not Country.objects.filter(pk=marketplace, is_deleted=False).exists():
        raise OnboardingError("The selected country id is invalid.")
    email, now = basic["email"], timezone.now()
    try:
        with transaction.atomic():
            existing = User.objects.select_for_update().filter(email__iexact=email).first()
            if existing is None:
                if bump(f"vendor-starts:{ip or '-'}", 3600) > MAX_STARTS_PER_HOUR:
                    raise OnboardingError(TOO_MANY)
                user = User.objects.create_user(
                    email,
                    basic["password"],
                    first_name=basic["first_name"],
                    last_name=basic["last_name"],
                    user_type="vendor",
                    status=1,  # pending: an administrator approves it (status 2)
                    vendor_application_status="0",
                    country_id=marketplace,
                    created_at=now,
                    updated_at=now,
                )
            else:
                user = _resume(existing, basic, marketplace, ip, now)
    except IntegrityError:  # two sign-ups with the same address at the same moment
        raise OnboardingError(EMAIL_TAKEN) from None
    _note_device(user, basic["device_type"], basic.get("device_token"), now)
    return user


def _resume(user: User, basic: dict, marketplace: int, ip: str, now: datetime) -> User:
    """An address that is already registered. Only its own unsubmitted application, and only with its password."""
    local, total = _resume_keys(user.email.lower(), ip or "-")
    if count(local) >= MAX_RESUME_FAILURES or count(total) >= MAX_RESUME_FAILURES * 5:
        raise OnboardingError(TOO_MANY)
    draft = (
        user.user_type == "vendor"
        and user.vendor_application_status == "0"
        and user.status not in (0, 3)
        and not user.is_deleted
    )
    if not user.check_password(basic["password"]) or not draft:
        bump(local, RESUME_LOCK_SECONDS)
        bump(total, RESUME_LOCK_SECONDS)
        raise OnboardingError(EMAIL_TAKEN)  # the same answer for "taken", "not yours" and "already submitted"
    cache.delete(local)
    user.first_name, user.last_name, user.country_id, user.updated_at = (
        basic["first_name"],
        basic["last_name"],
        marketplace,
        now,
    )
    user.save(update_fields=["first_name", "last_name", "country", "updated_at"])
    return user


def _note_device(user: User, device_type: str, device_token: str | None, now: datetime) -> None:
    row = UserDevice.objects.filter(user=user, is_deleted=False).order_by("id").first()
    if row is None:
        UserDevice.objects.create(
            user=user, device_type=device_type, device_token=device_token, created_at=now, updated_at=now
        )
    elif row.device_type != device_type or (device_token and row.device_token != device_token):
        UserDevice.objects.filter(pk=row.pk).update(
            device_type=device_type, device_token=device_token or row.device_token, updated_at=now
        )


# ---- saving the parts ----------------------------------------------------------------------------------------------


def _row(model, user: User):
    return model.objects.select_for_update().filter(user=user, is_deleted=False).order_by("id").first()


def _write(model, user: User, values: dict, now: datetime, **defaults):
    """Patch the vendor's row of `model` with `values`, or create it. `None` clears a column, except one that cannot be empty."""
    row = _row(model, user)
    if row is None:
        row = model(user=user, created_at=now, **defaults)
    for column, value in values.items():
        setattr(row, column, value)
    row.updated_at = now
    row.save()
    return row


def save(user: User, sections: Sections, *, marketplace: int, language_id: int) -> None:
    """Writes the parts that were sent. The caller has proven who the applicant is; this checks the application may change."""
    ensure_editable(user)
    now = timezone.now()
    with transaction.atomic():
        if sections.business or sections.legal_name:
            _save_business(user, sections, now)
        if sections.bank:
            _write(UserBankDetail, user, sections.bank, now)
        if sections.tax:
            _write(UserTaxDetail, user, sections.tax, now, country_id=str(marketplace), language_id=language_id)
        if sections.verify:
            values = dict(sections.verify)
            reference = values.pop("_country_ref", None)
            number = ascii_int(reference)
            if reference is not None:
                values["country_ref_id"] = number if number and Country.objects.filter(pk=number).exists() else None
            _write(AccountHolderInformation, user, values, now, language_id=language_id)
        if user.country_id != marketplace and user.vendor_application_status == "0":
            User.objects.filter(pk=user.pk).update(country_id=marketplace, updated_at=now)


def _save_business(user: User, sections: Sections, now: datetime) -> None:
    values = dict(sections.business)
    if sections.legal_name:
        values["business_name"] = sections.legal_name
    if values.get("mobile") is None:
        values.pop("mobile", None)  # the column cannot be empty; clearing a number is not a thing the form does
    row = _row(UserBusinessDetail, user)
    if row is not None:
        # A new number (or country code) is not proven yet. The "verified" flag only ever comes from the one-time code.
        changed = ("mobile" in values and values["mobile"] != row.mobile) or (
            "calling_code" in values and values["calling_code"] != row.calling_code
        )
        if changed:
            values["mobile_verified"], values["otp"] = False, ""
    _write(UserBusinessDetail, user, values, now, mobile="", mobile_verified=False)


# ---- submitting ----------------------------------------------------------------------------------------------------

_BUSINESS_COMMON = [
    ("business_name", "Legal name"),
    ("store_name", "Store name"),
    ("address_1", "Address"),
    ("business_website", "Business website"),
    ("calling_code", "Calling code"),
    ("mobile", "Mobile"),
]
REQUIRED_BUSINESS = {
    PANAMA: [*_BUSINESS_COMMON, ("city", "District"), ("state", "State"), ("township", "Township"), ("neighborhood", "Neighborhood"), ("street", "Street")],
    INDIA: [*_BUSINESS_COMMON, ("address_2", "Address 2"), ("city", "City"), ("state", "State"), ("neighborhood", "Neighborhood"), ("pin_code", "Pincode")],
}  # fmt: skip
REQUIRED_BANK = {
    PANAMA: [("user_bank_name", "User bank name"), ("account_number", "Account number"), ("account_type", "Account type"), ("account_holder", "Account holder")],
    INDIA: [("user_bank_name", "User bank name"), ("account_number", "Account number"), ("account_type", "Account type"), ("account_holder", "Account holder"), ("ifsc_code", "IFSC code")],
}  # fmt: skip
TAX_INDIVIDUAL = [
    ("fullname", "Full name"),
    ("citizenship_country", "Citizenship country"),
    ("national_id_no", "National ID number"),
]
TAX_ENTITY = [("type_of_beneficial_owner", "Type of beneficial owner"), ("organization", "Organization"), ("incorporation_country", "Incorporation country"), ("ruc", "RUC")]  # fmt: skip
REQUIRED_TAX_ADDRESS = {
    PANAMA: [("state", "State"), ("district", "District"), ("country", "Country"), ("neighborhood", "Neighborhood"), ("street", "Street"), ("address", "Address")],
    INDIA: [("state", "State"), ("district", "City"), ("country", "Country"), ("neighborhood", "Neighborhood"), ("address", "Address"), ("pincode", "Pincode")],
}  # fmt: skip
_VERIFY_COMMON = [
    ("first_name", "First name"), ("last_name", "Last name"), ("dob", "Date of birth"), ("identity_type", "Identity type"),
    ("id_no", "ID number"), ("id_expiry_date", "ID expiry date"), ("issuance_country", "Country"), ("email", "Email"),
    ("mobile", "Mobile"), ("calling_code", "Calling code"), ("state", "State"), ("city", "District"), ("country", "Country"),
    ("address", "Address"),
]  # fmt: skip
REQUIRED_VERIFY = {
    PANAMA: [*_VERIFY_COMMON, ("neighborhood", "Neighborhood"), ("street", "Street")],
    INDIA: [*_VERIFY_COMMON, ("middle_name", "Middle name")],
}  # fmt: skip


def _missing(row, fields, form: str) -> str | None:
    for column, name in fields:
        value = getattr(row, column, None) if row is not None else None
        if value is None or str(value).strip() == "":
            return f"{form}: {name} is required"
    return None


def problem_with(user: User, marketplace: int) -> str | None:
    """The first thing missing from the application as it is stored, or None when it can be submitted."""
    business = _row_plain(UserBusinessDetail, user)
    bank = _row_plain(UserBankDetail, user)
    tax = _row_plain(UserTaxDetail, user)
    verify = _row_plain(AccountHolderInformation, user)
    found = _missing(business, REQUIRED_BUSINESS[marketplace], "BusinessForm")
    # The phone code is optional, as it was in Laravel (which only needed the field to exist, 0 was accepted).
    # A proven number is still recorded in `mobile_verified` for the administrators to see.
    found = found or _missing(bank, REQUIRED_BANK[marketplace], "BankDetailsForm")
    if found is None:
        found = _missing(tax, [("tax_payer", "Tax payer")], "TaxForm")
    if found is None:
        payer = TAX_ENTITY if tax.tax_payer == "legal_entity" else TAX_INDIVIDUAL
        found = _missing(tax, payer, "TaxForm") or _missing(tax, REQUIRED_TAX_ADDRESS[marketplace], "TaxForm")
    if found is None and marketplace == INDIA and tax.tax_payer == "individual":
        found = _missing(bank, [("pan_number", "PAN number"), ("gst_number", "GST number")], "TaxForm")
    found = found or _missing(verify, REQUIRED_VERIFY[marketplace], "VerificationForm")
    if found is None and REQUIRE_DOCUMENTS and not UserDocument.objects.filter(user=user, is_deleted=False).exists():
        found = "Please upload your identity documents."
    if found is None and legal_name_taken(business.business_name, exclude=user):
        found = "Legal Name already exists!"
    return found


def _row_plain(model, user: User):
    return model.objects.filter(user=user, is_deleted=False).order_by("id").first()


def legal_name_taken(name: str | None, *, exclude: User | None = None) -> bool:
    """Is the legal name used by a vendor whose application was submitted? (Laravel `verifyVendorLegalName`.)"""
    if not name or not name.strip():
        return False
    taken = UserBusinessDetail.objects.filter(
        business_name__iexact=name.strip(),
        is_deleted=False,
        user__vendor_application_status="1",
        user__is_deleted=False,
    )
    return (taken.exclude(user=exclude) if exclude is not None else taken).exists()


@transaction.atomic
def submit(user: User, *, marketplace: int, language: str) -> None:
    """Closes the application for review: pending with the administrators, and locked against further edits."""
    ensure_editable(user)
    locked = User.objects.select_for_update().get(pk=user.pk)
    if problem := problem_with(locked, marketplace):
        raise OnboardingError(problem)
    now = timezone.now()
    User.objects.filter(pk=user.pk).update(
        vendor_application_status="1", prfl_edit_tkn_sts=False, prfl_edit_tkn=None, updated_at=now
    )
    vendor_mail.send_application_mail(
        kind="received", email=user.email, name=user.first_name or "", language=language if language == "es" else "en"
    )


# ---- small public checks -------------------------------------------------------------------------------------------


def check_ifsc(code: str) -> bool | None:
    """True if the bank lists the code, False if it does not, None when the lookup could not be made.

    Laravel pasted the code into the URL it fetched (`file_get_contents('https://ifsc.razorpay.com/' . $code)`): a
    caller could steer that request. The code must be an IFSC first, so nothing but 11 letters and digits is ever sent."""
    if not isinstance(code, str) or not IFSC_PATTERN.match(code.strip()):
        return False
    try:
        answer = requests.get(
            f"{IFSC_LOOKUP}{code.strip().upper()}", timeout=IFSC_TIMEOUT_SECONDS, allow_redirects=False
        )
    except requests.RequestException:
        logger.warning("IFSC lookup unavailable")
        return None
    if answer.status_code == 404:
        return False
    if answer.status_code != 200:
        return None
    try:
        return bool(answer.json().get("BANK"))
    except ValueError:
        return None
