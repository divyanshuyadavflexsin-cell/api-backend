"""The papers and pictures of a store (Laravel `StoreController`). They are tied to a store by the `increment_id` the
form was opened with, so they can be uploaded before the store exists.

Laravel let any signed-in user list, delete (the file too) and reorder ANY upload by its number. Here an upload can only
be touched by whoever uploaded it, by an admin, or by someone who may see the store it belongs to.
"""

import os

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.catalog.product_scopes import stores_visible_to
from apps.common.files import stored_file_url
from apps.uploads.storage import DOCUMENT_DIR_NAME, UploadError, save_document

from .models import Store, StoreDocument

PANAMA_KINDS = ("bank_or_credit", "certificate", "bill", "license", "store")
# India asks for one identity paper. The two names are what the old rows carry; older rows spelled them in other ways.
IDENTITY_KINDS = ("Aadhar", "Voter card")
LEGACY_IDENTITY_KINDS = ("Aadhar card", "adhar", "voter card", "Voter Id")
KINDS = (*PANAMA_KINDS, *IDENTITY_KINDS)  # the doc_type values an upload may have


class DocumentError(ValueError):
    """A refusal with a message that is safe to show."""


def _mine(user, document: StoreDocument) -> bool:
    if user.user_type == "admin" or document.uploaded_by == user.pk:
        return True
    if not document.increment_id:
        return False
    return stores_visible_to(user).filter(increment_id=document.increment_id).exists()


def _public(document: StoreDocument) -> dict:
    return {
        "id": document.pk,
        "increment_id": document.increment_id,
        "doc_type": document.doc_type,
        "image_name": document.image_name,
        "dir_name": document.dir_name,
        "position": document.position,
        "url": stored_file_url(document.image_name, document.dir_name or DOCUMENT_DIR_NAME),
    }


def upload(*, user, increment_id: str, kind: str, file) -> dict:
    increment_id = (increment_id or "").strip()
    if not increment_id or len(increment_id) > 255:
        raise DocumentError("The increment id field is required.")
    if kind not in KINDS:
        raise DocumentError("The document type is not valid.")
    existing = Store.objects.filter(increment_id=increment_id).first()
    if existing is not None and not stores_visible_to(user).filter(pk=existing.pk).exists():
        raise DocumentError("You cannot add files to this store.")  # the id belongs to somebody else's store
    try:
        saved = save_document(file, allow_word=False)  # the form lists images and PDF only
    except UploadError as error:
        raise DocumentError(str(error)) from None
    with transaction.atomic():
        last = (
            StoreDocument.objects.filter(increment_id=increment_id, is_deleted=False)
            .order_by("-position")
            .values_list("position", flat=True)
            .first()
        )
        now = timezone.now()
        document = StoreDocument.objects.create(
            increment_id=increment_id,
            doc_type=kind,
            image_name=saved["image_name"],
            dir_name=saved["dir_name"],
            doc_files=f"{saved['dir_name']}/{saved['image_name']}",
            position=0 if last is None else last + 1,
            uploaded_by=user.pk,
            created_at=now,
            updated_at=now,
        )
    return _public(document)


def listing(*, user, store_id: str, increment_id: str) -> dict[str, list[dict]]:
    if store_id:
        store = stores_visible_to(user).filter(pk=store_id).first() if store_id.isdigit() else None
        if store is None:
            raise DocumentError("Store not found")
        increment_id = store.increment_id or ""
    elif not increment_id:
        raise DocumentError("store_id or increment_id is required.")
    rows = StoreDocument.objects.filter(increment_id=increment_id, doc_type__in=KINDS, is_deleted=False)
    if not store_id and user.user_type != "admin":
        # a form that is still open: only its own uploads, or those of a store the user may see
        visible = stores_visible_to(user).filter(increment_id=increment_id).exists()
        if not visible:
            rows = rows.filter(uploaded_by=user.pk)
    out: dict[str, list[dict]] = {}
    for row in rows.order_by("position", "id"):
        out.setdefault(row.doc_type, []).append(_public(row))
    return out


@transaction.atomic
def remove(*, user, document_id) -> None:
    document = (
        StoreDocument.objects.select_for_update()
        .filter(pk=document_id if str(document_id).isdigit() else 0, doc_type__in=KINDS, is_deleted=False)
        .first()
    )
    if document is None or not _mine(user, document):
        raise DocumentError("Document not found.")
    path = settings.UPLOAD_ROOT / (document.dir_name or DOCUMENT_DIR_NAME) / os.path.basename(document.image_name or "")
    document.is_deleted, document.position, document.updated_at = True, None, timezone.now()
    document.save(update_fields=["is_deleted", "position", "updated_at"])
    if document.image_name and path.is_file():
        path.unlink()
    rest = StoreDocument.objects.filter(increment_id=document.increment_id, is_deleted=False).order_by("position", "id")
    for index, other in enumerate(rest):  # close the gap, as Laravel did
        if other.position != index:
            StoreDocument.objects.filter(pk=other.pk).update(position=index)


@transaction.atomic
def reorder(*, user, increment_id: str, items) -> None:
    if not isinstance(items, list) or not items:
        raise DocumentError("The images field is required.")
    for item in items:
        if (
            not isinstance(item, dict)
            or not str(item.get("id", "")).isdigit()
            or not str(item.get("position", "")).isdigit()
        ):
            raise DocumentError("Each image needs a numeric id and position.")
    ids = [int(i["id"]) for i in items]
    documents = {d.pk: d for d in StoreDocument.objects.filter(pk__in=ids, increment_id=increment_id, is_deleted=False)}
    if len(documents) != len(set(ids)) or not all(_mine(user, d) for d in documents.values()):
        raise DocumentError("Document not found.")
    for item in items:
        StoreDocument.objects.filter(pk=int(item["id"])).update(position=int(item["position"]))
