"""Creating, changing and deleting stores. Laravel checked only the country on delete, and on every save it set
`created_by` to whoever was editing, so an admin who fixed a typo became the owner of a vendor's store."""

from django.db import transaction
from django.utils import timezone

from apps.accounts.staff_scopes import staff_users_visible_to
from apps.catalog.product_scopes import stores_visible_to
from apps.catalog.translation import Translator, get_translator, safe_translate
from apps.locations.models import Language, State

from . import store_documents
from .models import Store, StoreAddress, StoreBankDetail, StoreGallery, StoreStaff, StoreTiming
from .store_input import PANAMA

LANGUAGES = ("en", "es")  # every text is stored in both


class StoreError(ValueError):
    """A refusal with a message that is safe to show."""


def delete_store(*, user, store_id: int, country_id: int) -> bool:
    """Hide a store (soft delete). Only a store the user may see can be deleted; False if there is no such store."""
    store = stores_visible_to(user).filter(pk=store_id, country_id=country_id).first()
    if store is None:
        return False
    store.is_deleted, store.updated_at = True, timezone.now()
    store.save(update_fields=["is_deleted", "updated_at"])
    return True


def _languages() -> dict[str, Language]:
    found = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    if len(found) < len(LANGUAGES):
        raise StoreError("The languages are not set up.")
    return found


def _check_state(state_id, country_id: int, label: str) -> None:
    if state_id is not None and not State.objects.filter(pk=state_id, country_id=country_id).exists():
        raise StoreError(f"The {label} is not valid.")


def _write_addresses(store: Store, d: dict, country_id: int, translator: Translator) -> None:
    now = timezone.now()
    for code, language in _languages().items():

        def tr(text: str, code=code) -> str:
            return safe_translate(text, d["from_language"], code, translator) if text else text

        StoreAddress.objects.update_or_create(
            store=store,
            language=language,
            defaults={
                "store_name": tr(d["store_name"]),
                "latitude": d["latitude"],
                "longitude": d["longitude"],
                "country_id": country_id,
                "state_id": d["state_id"],
                "address_line_1": tr(d["address_line_1"]),
                "address_1": tr(d["address_1"]),
                "address_2": tr(d["address_2"]),
                "city": tr(d["city"]),
                "township": tr(d["township"]),
                "neighborhood": tr(d["neighborhood"]),
                "store_logo": d["store_logo"] or None,
                "updated_at": now,
            },
        )


def _write_bank(store: Store, d: dict, country_id: int, translator: Translator) -> None:
    if not any(d[k] for k in ("bank_name", "account_holder_name", "account_number", "bank_state_id")):
        return  # a draft with no bank details yet
    now = timezone.now()
    for code, language in _languages().items():

        def tr(text: str, code=code) -> str:
            return safe_translate(text, d["from_language"], code, translator) if text else text

        StoreBankDetail.objects.update_or_create(
            store=store,
            language=language,
            defaults={
                "country_id": d["bank_country_id"] or country_id,
                "state_id": d["bank_state_id"],
                "bank_name": d["bank_name"] if d["bank_name"].isdigit() else tr(d["bank_name"]),
                "account_holder_name": tr(d["account_holder_name"]),
                "account_number": d["account_number"],
                "account_type": d["account_type"],
                "aba_number": d["aba_number"],
                "address_1": tr(d["bank_address_1"]),
                "address_2": tr(d["bank_address_2"]),
                "city": tr(d["bank_city"]),
                "township": tr(d["bank_township"]),
                "neighborhood": tr(d["bank_neighborhood"]),
                "bank_latitude": d["bank_latitude"],
                "bank_longitude": d["bank_longitude"],
                "updated_at": now,
            },
        )


def _write_hours(store: Store, hours: list[dict]) -> None:
    """Day and status are codes ("Monday", "open"), the same in every language. Laravel translated them, and the
    Spanish rows in the data hold "cerca" (near) for "close" and even a saved error page."""
    now = timezone.now()
    for language in _languages().values():
        for entry in hours:
            StoreTiming.objects.update_or_create(
                store=store,
                language=language,
                day=entry["day"],
                defaults={
                    "status": entry["status"],
                    "opening_time": entry["from"],
                    "closing_time": entry["to"],
                    "updated_at": now,
                },
            )


def _write_staff(store: Store, user, country_id: int, ids: list[int]) -> None:
    allowed = set(staff_users_visible_to(user, country_id).filter(pk__in=ids).values_list("pk", flat=True))
    if set(ids) - allowed:
        raise StoreError("One of the staff members is not valid.")
    StoreStaff.objects.filter(store=store).exclude(user_id__in=ids).delete()
    for staff_id in ids:
        StoreStaff.objects.get_or_create(store=store, user_id=staff_id)


def _check_documents(user, country_id: int, increment_id: str) -> None:
    """Panama needs four papers, India one identity paper, before a store goes live."""
    have = store_documents.listing(user=user, store_id="", increment_id=increment_id)
    if country_id == PANAMA:
        for kind, label in (
            ("bank_or_credit", "Bank or Credit Card Statement"),
            ("license", "Business License"),
            ("bill", "Utility Bill"),
            ("certificate", "Certificate of Public Registry"),
        ):
            if not have.get(kind):
                raise StoreError(f"Please upload {label}.")
    elif not any(have.get(kind) for kind in store_documents.IDENTITY_KINDS):
        raise StoreError("Please upload Store Document.")


@transaction.atomic
def save_store(
    *,
    user,
    country_id: int,
    data: dict,
    store_id: int | None = None,
    draft: bool = False,
    translator: Translator | None = None,
) -> Store:
    """Create a store, or change one the user may see. A draft keeps whatever was filled in; a full save publishes."""
    translator = translator or get_translator()
    now = timezone.now()
    if store_id is not None:
        store = stores_visible_to(user).filter(pk=store_id).select_for_update().first()
        if store is None:
            raise StoreError("Store not found")
        country_id = store.country_id or country_id  # a store stays in its country
    else:
        store = Store(created_by=user.pk, country_id=country_id, created_at=now)
        if Store.objects.filter(increment_id=data["increment_id"]).exists():
            raise StoreError("This increment id is already used.")
    if store.pk is not None and store.increment_id and data["increment_id"] != store.increment_id:
        data = {**data, "increment_id": store.increment_id}  # the uploads are tied to it; it never changes
    _check_state(data["state_id"], country_id, "state")
    _check_state(data["bank_state_id"], data["bank_country_id"] or country_id, "bank state")
    if not draft:
        _check_documents(user, country_id, data["increment_id"])

    store.increment_id = data["increment_id"]
    store.ruc, store.email, store.website = data["ruc"] or None, data["email"] or None, data["website"] or None
    store.store_reg_id = data["store_reg_id"] or None
    store.calling_code, store.mobile = data["calling_code"] or None, data["mobile"] or None
    if not draft:
        store.status = True  # Laravel left a finished draft as a draft when it was saved through the update call
    elif store_id is None:
        store.status = False
    # a draft saved on a store that is already live does not take it offline (Laravel did)
    store.updated_at = now
    store.save()

    _write_addresses(store, data, country_id, translator)
    _write_bank(store, data, country_id, translator)
    _write_hours(store, data["open_hours"])
    if data["images"] is not None:
        StoreGallery.objects.filter(store=store).delete()
        StoreGallery.objects.bulk_create(
            [StoreGallery(store=store, created_at=now, updated_at=now, **image) for image in data["images"]]
        )
    if data["staff_sent"]:
        _write_staff(store, user, country_id, data["staff_ids"])
    return store
