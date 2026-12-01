# ruff: noqa: E501
"""What a vendor applicant sees of their own application (storefront Phase 6): the sign-up form's prefill
(`vendor-signup-details`), the signed-in vendor's saved forms (`vendor/panama/user_details`,
`vendor/india/user_details`) and their documents.

Laravel returned the raw rows, with the one-time code column inside and, for `vendor/india/user_details`, a method that
does not exist (the route always failed). Here every part is an explicit dict of the fields the forms use.
"""

from apps.accounts.models import User
from apps.common.api import laravel_datetime
from apps.common.files import storage_file_url

from .models import AccountHolderInformation, UserBankDetail, UserBusinessDetail, UserDocument, UserTaxDetail
from .onboarding_input import INDIA


def _first(model, user: User):
    return model.objects.filter(user=user, is_deleted=False).order_by("id").first()


def _business(row: UserBusinessDetail | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row.pk,
        "user_id": row.user_id,
        "business_name": row.business_name,
        "store_name": row.store_name,
        "calling_code": row.calling_code,
        "mobile": row.mobile,
        "mobile_verified": row.mobile_verified,
        "address_1": row.address_1,
        "address_2": row.address_2,
        "state": row.state,
        "township": row.township,
        "neighborhood": row.neighborhood,
        "street": row.street,
        "business_website": row.business_website,
        "city": row.city,
        "pin_code": row.pin_code,
        "lat": row.lat,
        "long": row.long,
        "address": row.address_1,  # the names the web form uses
        "district": row.city,
        "pincode": row.pin_code,
    }


def _bank(row: UserBankDetail | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row.pk,
        "user_id": row.user_id,
        "user_bank_name": row.user_bank_name,
        "account_number": row.account_number,
        "account_type": row.account_type,
        "account_holder": row.account_holder,
        "ifsc_code": row.ifsc_code,
        "gst_number": row.gst_number,
        "pan_number": row.pan_number,
    }


def _tax(row: UserTaxDetail | None, bank: UserBankDetail | None, marketplace: int) -> dict | None:
    """Laravel `UserTaxDetailsIndiaResource` / `UserTaxDetailsPanamaResource` (the India one read gst and pan from the tax row,
    which has no such columns: they are kept with the bank details, so they are read from there)."""
    if row is None:
        return None
    if row.tax_payer == "individual":
        item = {
            "fullname": row.fullname,
            "citizenship_country": row.citizenship_country,
            "national_id_no": row.national_id_no,
        }
        if marketplace == INDIA:
            item |= {"pan_number": bank.pan_number if bank else None, "gst_number": bank.gst_number if bank else None}
    else:
        item = {"type_of_beneficial_owner": row.type_of_beneficial_owner, "organization": row.organization, "incorporation_country": row.incorporation_country, "ruc": row.ruc}  # fmt: skip
    if marketplace == INDIA:
        permanent = {"state": row.state, "city": row.district, "address": row.address, "pincode": row.pincode, "country": row.country, "neighborhood": row.neighborhood}  # fmt: skip
        mailing = {"mailing_state": row.mailing_state, "mailing_city": row.mailing_district, "mailing_address": row.mailing_address, "mailing_pincode": row.mailing_pincode, "country": row.mailing_country, "mailing_neighborhood": row.mailing_neighborhood, "po_box": row.mailing_po_box, "mailing_same_as_permanent": row.mailing_same_as_permanent}  # fmt: skip
    else:
        permanent = {"state": row.state, "district": row.district, "township": row.township, "address": row.address, "neighborhood": row.neighborhood, "street": row.street, "country": row.country, "po_box": row.po_box, "lat": row.lat, "long": row.long}  # fmt: skip
        mailing = {"mailing_same_as_permanent": row.mailing_same_as_permanent, "mailing_state": row.mailing_state, "mailing_district": row.mailing_district, "country": row.mailing_country, "mailing_neighborhood": row.mailing_neighborhood, "mailing_township": row.mailing_township, "mailing_street": row.mailing_street, "mailing_address": row.mailing_address, "mailing_lat": row.mailing_lat, "mailing_long": row.mailing_long, "po_box": row.mailing_po_box, "region": row.region}  # fmt: skip
    return {"tax_payer": row.tax_payer, "item": [item], "permanent_address": permanent, "mailing_address": mailing}


def _verification(row: AccountHolderInformation | None) -> dict | None:
    """Laravel `UserVerificationDetailsResource`."""
    if row is None:
        return None
    if (row.country or "").lower() == "panama":
        address = {"state": row.state, "district": row.city, "township": row.township, "address": row.address, "neighborhood": row.neighborhood, "street": row.street, "country": row.country}  # fmt: skip
    else:
        address = {"state": row.state, "district": row.city, "address": row.address, "pincode": row.pincode, "street": row.street, "country": row.country}  # fmt: skip
    return {
        "first_name": row.first_name,
        "last_name": row.last_name,
        "middle_name": row.middle_name,
        "dob": row.dob.isoformat() if row.dob else None,
        "gender": row.gender,
        "identity_type": row.identity_type,
        "id_no": row.id_no,
        "id_expiry_date": row.id_expiry_date.isoformat() if row.id_expiry_date else None,
        "country": row.country_ref_id,
        "email": row.email,
        "mobile": row.mobile,
        "calling_code": row.calling_code,
        "permanent_address": address,
    }


def signup_details(user: User) -> dict:
    """`vendor-signup-details`: everything saved so far, so the form can be filled in again."""
    bank = _first(UserBankDetail, user)
    return {
        "user": {
            "id": user.pk,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "country_id": user.country_id,
            "user_type": user.user_type,
        },
        "userBusinessDetails": _business(_first(UserBusinessDetail, user)),
        "userBankDetails": _bank(bank),
        "userTaxDetails": _tax(_first(UserTaxDetail, user), bank, user.country_id or 0),
        "VerificationDetails": _verification(_first(AccountHolderInformation, user)),
    }


def saved_details(user: User, marketplace: int) -> dict:
    """`vendor/panama/user_details` and `vendor/india/user_details`: the signed-in vendor's saved forms."""
    business, bank = _first(UserBusinessDetail, user), _first(UserBankDetail, user)
    tax, verification = _first(UserTaxDetail, user), _first(AccountHolderInformation, user)
    b = _business(business) or {}
    k = _bank(bank) or {}
    keys = (
        "store_name",
        "calling_code",
        "mobile",
        "address_1",
        "state",
        "mobile_verified",
        "business_website",
        "neighborhood",
    )
    detail = {"legal_name": b.get("business_name"), **{key: b.get(key) for key in keys}} if business else None
    if detail is not None:
        detail |= ({"address_2": b.get("address_2"), "city": b.get("city"), "pincode": b.get("pin_code")} if marketplace == INDIA else {"street": b.get("street"), "district": b.get("city"), "township": b.get("township")})  # fmt: skip
    bank_keys = ("user_bank_name", "account_number", "account_type", "account_holder") + (
        ("ifsc_code",) if marketplace == INDIA else ()
    )
    return {
        "business_detail": detail,
        "bank_detail": {key: k.get(key) for key in bank_keys} if bank else None,
        "tax_detail": _tax(tax, bank, marketplace),
        "verification_detail": _verification(verification),
    }


def document(row: UserDocument) -> dict:
    return {
        "id": row.pk,
        "user_id": row.user_id,
        "filename": row.filename,
        "document_type": row.document_type,
        "path": row.path,
        "url": storage_file_url(row.path),
        "created_at": laravel_datetime(row.created_at),
        "updated_at": laravel_datetime(row.updated_at),
    }
