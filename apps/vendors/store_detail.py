"""The full record of one store: what the view screen shows and the edit form starts from."""

from django.db.models import Q

from apps.accounts.models import StaffMember
from apps.common.api import laravel_datetime
from apps.common.files import profile_image_url, stored_file_url
from apps.locations.reference_selectors import account_type_name, bank_name

from .models import Store, StoreAddress, StoreBankDetail, StoreDocument, StoreGallery, StoreStaff, StoreTiming
from .store_documents import IDENTITY_KINDS, LEGACY_IDENTITY_KINDS
from .store_input import DAYS

# the document kinds a store has, by the `doc_type` the upload gave them
DOCUMENT_KINDS = {
    "bank_or_credit": "bank_account_statement_or_credit_card_statement",
    "certificate": "certificate_of_public_registry",
    "bill": "utility_bill",
    "license": "business_license",
    "store": "store",
}


def _for_language(rows, language_id: int):
    """One row per language exists; pick the wanted language, else the first one."""
    rows = list(rows)
    return next((r for r in rows if r.language_id == language_id), rows[0] if rows else None)


def _address(store: Store, language_id: int) -> dict:
    row = _for_language(
        StoreAddress.objects.filter(store=store).select_related("country", "state").order_by("id"), language_id
    )
    if row is None:
        return {}
    return {
        "store_name": row.store_name or "",
        "store_logo": row.store_logo,
        "dir_name": row.dir_name,
        "store_logo_url": stored_file_url(row.store_logo, row.dir_name or "store_documents"),
        "latitude": row.latitude,
        "longitude": row.longitude,
        "country_id": row.country_id,
        "country_name": row.country.name if row.country_id else None,
        "state_id": row.state_id,
        "state_name": row.state.name if row.state_id else None,
        "address_line_1": row.address_line_1,
        "address_1": row.address_1,
        "address_2": row.address_2,
        "city": row.city,
        "township": row.township,
        "neighborhood": row.neighborhood,
    }


def _bank(store: Store, language_id: int) -> dict:
    row = _for_language(
        StoreBankDetail.objects.filter(store=store).select_related("country", "state").order_by("id"), language_id
    )
    if row is None:
        return {}
    return {
        "bank_name": row.bank_name,
        "bank_name_label": bank_name(row.bank_name),
        "account_holder_name": row.account_holder_name,
        "account_number": row.account_number,
        "account_type": row.account_type,
        "account_type_name": account_type_name(row.account_type),
        "aba_number": row.aba_number,
        "country_id": row.country_id,
        "country_name": row.country.name if row.country_id else None,
        "state_id": row.state_id,
        "state_name": row.state.name if row.state_id else None,
        "address_1": row.address_1,
        "address_2": row.address_2,
        "city": row.city,
        "township": row.township,
        "neighborhood": row.neighborhood,
        "bank_latitude": row.bank_latitude,
        "bank_longitude": row.bank_longitude,
    }


def _hours(store: Store) -> list[dict]:
    """One line per day. Day and status are language-neutral codes; the Spanish rows of the old data hold bad
    translations ("cerca" for close) and even a saved error page, so only rows with a real day and status count."""
    canonical = {d.lower(): d for d in DAYS}
    seen: dict[str, dict] = {}
    for r in StoreTiming.objects.filter(store=store).order_by("id"):
        day, status = canonical.get((r.day or "").strip().lower()), (r.status or "").strip().lower()
        if day is None or status not in ("open", "close") or day in seen:
            continue
        seen[day] = {
            "day": day,
            "status": status,
            "from": r.opening_time.strftime("%H:%M") if r.opening_time else None,
            "to": r.closing_time.strftime("%H:%M") if r.closing_time else None,
        }
    return list(seen.values())


def _staff(store: Store, language_id: int) -> list[dict]:
    people = []
    for link in StoreStaff.objects.filter(store=store).select_related("user").order_by("id"):
        member = _for_language(StaffMember.objects.filter(user=link.user, is_deleted=False).order_by("id"), language_id)
        people.append(
            {
                "id": link.user_id,
                "email": link.user.email,
                "first_name": member.first_name if member else link.user.first_name,
                "last_name": member.last_name if member else link.user.last_name,
                "employee_position_name": member.employee_position_name if member else "",
                "image_name": member.image_name if member else None,
                "dir_name": member.dir_name if member else None,
                "image_url": profile_image_url(member.image_name, member.dir_name) if member else None,
            }
        )
    return people


def _file(row: StoreDocument) -> dict:
    return {
        "id": row.pk,
        "doc_type": row.doc_type,
        "image_name": row.image_name,
        "dir_name": row.dir_name,
        "position": row.position,
        "url": stored_file_url(row.image_name, row.dir_name or "store_documents"),
    }


def _documents(store: Store) -> dict[str, list[dict]]:
    """The uploaded papers and pictures, by kind. Uploads are tied to the store by the `increment_id` the form was
    opened with; the old `store_documents.doc_files` text holds a stale copy of them and is not read.

    India's identity paper (`identity`) was also saved with the store's own id in the old data, so both are read."""
    out: dict[str, list[dict]] = {key: [] for key in DOCUMENT_KINDS.values()}
    out["identity"] = []
    live = StoreDocument.objects.filter(is_deleted=False)
    if store.increment_id:
        rows = live.filter(increment_id=store.increment_id, doc_type__in=DOCUMENT_KINDS).order_by("position", "id")
        for row in rows:
            out[DOCUMENT_KINDS[row.doc_type]].append(_file(row))
    identity_types = (*IDENTITY_KINDS, *LEGACY_IDENTITY_KINDS)
    wanted = Q(doc_type__in=identity_types) & (Q(store_id=store.pk) | Q(increment_id=store.increment_id or None))
    out["identity"] = [_file(r) for r in live.filter(wanted).order_by("position", "id")]
    return out


def store_detail(store: Store, language_id: int) -> dict:
    address = _address(store, language_id)
    return {
        "id": store.pk,
        "increment_id": store.increment_id,
        "store_reg_id": store.store_reg_id,
        "country_id": store.country_id,
        "created_by": store.created_by,
        "status": 1 if store.status else 0,
        "ruc": store.ruc,
        "email": store.email,
        "website": store.website,
        "calling_code": store.calling_code,
        "mobile": store.mobile,
        "created_at": laravel_datetime(store.created_at),
        "store_name": address.get("store_name", ""),
        "address": address,
        "bank_details": _bank(store, language_id),
        "open_hours": _hours(store),
        "images": [
            {
                "image_name": g.image_name,
                "dir_name": g.dir_name,
                "url": stored_file_url(g.image_name, g.dir_name or "store_documents"),
            }
            for g in StoreGallery.objects.filter(store=store, is_deleted=False).order_by("id")
        ],
        "documents": _documents(store),
        "staff": _staff(store, language_id),
    }
