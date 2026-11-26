"""One vendor's application as the admin reviews it: the four parts the vendor filled in, the documents they sent and
the comments made on each part. Laravel returned the raw models (and a different shape for India and Panama); here
every part is one flat dict whatever the country."""

from apps.accounts.models import User
from apps.common.api import laravel_datetime
from apps.common.files import storage_file_url
from apps.locations.reference_selectors import account_type_name, bank_name

from .models import (
    AccountHolderInformation,
    UserBankDetail,
    UserBusinessDetail,
    UserDocument,
    UserTaxDetail,
    VendorApplicationComment,
)

# The comment type ("0" to "3") is the part of the application the comment is about.
SECTION_KEYS = {"0": "business_details", "1": "bank_details", "2": "tax_details", "3": "verification_details"}


def _latest(model, vendor: User):
    return model.objects.filter(user=vendor, is_deleted=False).order_by("-id").first()


def _business(vendor: User) -> dict | None:
    row = _latest(UserBusinessDetail, vendor)
    if row is None:
        return None
    return {
        "legal_name": row.business_name,
        "store_name": row.store_name,
        "business_website": row.business_website,
        "calling_code": row.calling_code,
        "mobile": row.mobile,
        "state": row.state,
        "district": row.city,
        "township": row.township,
        "neighborhood": row.neighborhood,
        "street": row.street,
        "address_1": row.address_1,
        "address_2": row.address_2,
        "pincode": row.pin_code,
        "lat": row.lat,
        "long": row.long,
    }


def _bank(vendor: User) -> dict | None:
    row = _latest(UserBankDetail, vendor)
    if row is None:
        return None
    return {
        "bank_name": bank_name(row.user_bank_name),
        "account_type": account_type_name(row.account_type),
        "account_holder": row.account_holder,
        "account_number": row.account_number,
        "ifsc_code": row.ifsc_code,
        "gst_number": row.gst_number,
        "pan_number": row.pan_number,
    }


_TAX_FIELDS = (
    "tax_payer fullname citizenship_country national_id_no type_of_beneficial_owner organization "
    "incorporation_country ruc country state district township neighborhood street address pincode po_box lat long "
    "mailing_same_as_permanent mailing_country mailing_state mailing_district mailing_township mailing_neighborhood "
    "mailing_street mailing_address mailing_pincode mailing_po_box mailing_lat mailing_long region"
).split()


def _tax(vendor: User) -> dict | None:
    row = _latest(UserTaxDetail, vendor)
    if row is None:
        return None
    data = {name: getattr(row, name) for name in _TAX_FIELDS}
    data["mailing_same_as_permanent"] = row.mailing_same_as_permanent == "true"
    return data


_VERIFICATION_FIELDS = (
    "first_name middle_name last_name gender identity_type id_no issuance_country email calling_code mobile "
    "country state township neighborhood street address pincode"
).split()


def _verification(vendor: User) -> dict | None:
    row = _latest(AccountHolderInformation, vendor)
    if row is None:
        return None
    data = {name: getattr(row, name) for name in _VERIFICATION_FIELDS}
    data["district"] = row.city
    data["dob"] = row.dob.isoformat() if row.dob else None
    data["id_expiry_date"] = row.id_expiry_date.isoformat() if row.id_expiry_date else None
    return data


def _documents(vendor: User) -> list[dict]:
    rows = UserDocument.objects.filter(user=vendor, is_deleted=False).order_by("id")
    return [
        {"id": d.pk, "filename": d.filename, "document_type": d.document_type, "url": storage_file_url(d.path)}
        for d in rows
    ]


def _comments(vendor: User) -> dict[str, list[dict]]:
    rows = list(VendorApplicationComment.objects.filter(user=vendor).order_by("-created_at", "-id"))
    names = {
        u.pk: u for u in User.objects.filter(pk__in={c.comment_by for c in rows}).only("id", "first_name", "last_name")
    }
    grouped: dict[str, list[dict]] = {key: [] for key in SECTION_KEYS.values()}
    for c in rows:
        who = names.get(c.comment_by)
        grouped[SECTION_KEYS[c.type]].append(
            {
                "id": c.pk,
                "comment": c.comment,
                "status": c.status,
                "created_at": laravel_datetime(c.created_at),
                "commented_by": {
                    "first_name": who.first_name if who else "",
                    "last_name": who.last_name if who else "",
                },
            }
        )
    return grouped


def vendor_detail(vendor: User) -> dict:
    return {
        "user": {
            "id": vendor.pk,
            "first_name": vendor.first_name,
            "last_name": vendor.last_name,
            "email": vendor.email,
            "status": vendor.status,
            "country_id": vendor.country_id,
            "created_at": laravel_datetime(vendor.created_at),
        },
        "business": _business(vendor),
        "bank": _bank(vendor),
        "tax": _tax(vendor),
        "verification": _verification(vendor),
        "documents": _documents(vendor),
        "comments": _comments(vendor),
    }
