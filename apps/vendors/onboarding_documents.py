"""The identity and business papers of a vendor application (Laravel `VendorController@uploadDocuments`, `getDocuments`,
`deleteDocument`).

Laravel took the owner from a `user_id` in the form: anyone could add papers to, list (with links) and delete the papers
of any applicant, and a failed upload echoed the exception text. Here the owner is the proven applicant, papers are
checked for what they really are, stored under a random name, capped in number, and changed only while the application
may be changed.
"""

import re
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.uploads.storage import UploadError, save_document

from . import onboarding_selectors as selectors
from .models import UserDocument
from .onboarding_auth import OnboardingError, ensure_editable

DIRECTORY = "documents"  # the folder the old papers are in as well (served under /storage/documents)
MAX_DOCUMENTS = 30
_TYPE = re.compile(r"^[A-Za-z0-9_ -]{1,60}$")


def upload(user: User, *, document_type, file) -> dict:
    ensure_editable(user)
    kind = document_type.strip() if isinstance(document_type, str) else ""
    if not kind:
        raise OnboardingError("The document type field is required.")
    if not _TYPE.match(kind):
        raise OnboardingError("The document type is not valid.")
    if file is None:
        raise OnboardingError("The document field is required.")
    if UserDocument.objects.filter(user=user, is_deleted=False).count() >= MAX_DOCUMENTS:
        raise OnboardingError("You have uploaded the most documents allowed.")
    try:
        saved = save_document(file, directory=DIRECTORY, secret_name=True)
    except UploadError as error:
        raise OnboardingError(str(error)) from None
    now = timezone.now()
    row = UserDocument.objects.create(
        user=user,
        filename=saved["original_name"],
        document_type=kind,
        path=f"{DIRECTORY}/{saved['image_name']}",
        created_at=now,
        updated_at=now,
    )
    return selectors.document(row)


def listing(user: User) -> tuple[dict[str, list[dict]], dict[str, int]]:
    """(documents by type, how many of each type), the applicant's own only."""
    grouped: dict[str, list[dict]] = {}
    for row in UserDocument.objects.filter(user=user, is_deleted=False).order_by("id"):
        grouped.setdefault(row.document_type, []).append(selectors.document(row))
    return grouped, {kind: len(rows) for kind, rows in grouped.items()}


@transaction.atomic
def remove(user: User, document_id) -> None:
    ensure_editable(user)
    if not str(document_id).isascii() or not str(document_id).isdigit() or len(str(document_id)) > 18:
        raise OnboardingError("ID is required.")
    row = UserDocument.objects.select_for_update().filter(pk=int(document_id), user=user, is_deleted=False).first()
    if row is None:
        raise OnboardingError("Document not found.")  # also what somebody else's paper looks like
    path = row.path
    row.delete()
    transaction.on_commit(lambda: _erase(path))


def _erase(path: str) -> None:
    """Deletes the stored file, but only one inside the documents folder (an old row may hold any text as its path)."""
    root = (settings.UPLOAD_ROOT / DIRECTORY).resolve()
    target = (settings.UPLOAD_ROOT / path).resolve()
    if root in target.parents and target.is_file():
        Path(target).unlink(missing_ok=True)
