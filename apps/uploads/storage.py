"""Saving an uploaded picture to disk after checking it really is one (task B7).

The browser used to push files straight to S3 with keys that were in the page. Now the API receives the file,
checks it and stores it, so the browser never holds storage credentials.
"""

import re
import uuid
import zipfile
from io import BytesIO

from django.conf import settings
from PIL import Image, UnidentifiedImageError

MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}


class UploadError(ValueError):
    """A message that is safe to show to the person who uploaded."""


def save_image(upload) -> dict:
    """Stores an uploaded image and returns {"image_name", "dir_name"} (the two columns the tables keep)."""
    if upload.size > MAX_BYTES:
        raise UploadError("Image must not exceed 10MB.")
    data = upload.read()
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
            kind = image.format
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise UploadError("The file is not a valid image.") from None
    if kind not in EXTENSIONS:
        raise UploadError("Only JPG, PNG, GIF and WEBP images are allowed.")

    folder = settings.UPLOAD_ROOT / settings.UPLOAD_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{EXTENSIONS[kind]}"  # never the client's file name
    (folder / name).write_bytes(data)
    return {"image_name": name, "dir_name": settings.UPLOAD_DIR_NAME}


DOCUMENT_DIR_NAME = "store_documents"  # the folder name the old data and every stored URL already use
_SIGNATURES = {"pdf": (b"%PDF-",), "doc": (b"\xd0\xcf\x11\xe0",), "docx": (b"PK\x03\x04",)}


def _clean_name(original: str, extension: str) -> str:
    """A readable but safe name: letters, digits, dot, dash and underscore only, never a path."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", (original or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1].rsplit(".", 1)[0])
    return f"{stem.strip('._-')[:80] or 'document'}.{extension}"


def _is_word_zip(data: bytes) -> bool:
    try:
        return any(n.startswith("word/") for n in zipfile.ZipFile(BytesIO(data)).namelist())
    except zipfile.BadZipFile:
        return False


def save_document(
    upload, *, directory: str = DOCUMENT_DIR_NAME, secret_name: bool = False, allow_word: bool = True
) -> dict:
    """Stores a paper (picture, PDF or, unless `allow_word` is off, Word file) after checking what it really is.

    Laravel accepted a file by the extension in its name and kept the client's own file name.
    `secret_name` stores it under a random 128-bit name (identity papers: nobody can guess the link, and the name of the
    person never appears in it). The cleaned original name comes back as `original_name` for showing to its owner."""
    if upload.size > MAX_BYTES:
        raise UploadError("The file must not exceed 10MB.")
    data = upload.read()
    original = getattr(upload, "name", "") or ""
    claimed = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    allowed = {"jpg", "jpeg", "png", "tif", "tiff", "pdf"} | ({"doc", "docx"} if allow_word else set())
    if claimed not in allowed:
        raise UploadError(
            "Only JPG, PNG, TIFF, PDF, DOC and DOCX files are allowed."
            if allow_word
            else "Only JPG, PNG, TIFF and PDF files are allowed."
        )
    if claimed in ("jpg", "jpeg", "png", "tif", "tiff"):
        try:
            with Image.open(BytesIO(data)) as image:
                image.verify()
                kind = image.format
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
            raise UploadError("The file is not a valid image.") from None
        if kind not in ("JPEG", "PNG", "TIFF"):
            raise UploadError("Only JPG, PNG and TIFF pictures are allowed.")
        extension = "tif" if kind == "TIFF" else EXTENSIONS[kind]
    else:
        extension = claimed
        if not data.startswith(_SIGNATURES[claimed]):
            raise UploadError(f"The file is not a valid {claimed.upper()} file.")
        if claimed == "docx" and not _is_word_zip(data):
            raise UploadError("The file is not a valid DOCX file.")
    folder = settings.UPLOAD_ROOT / directory
    folder.mkdir(parents=True, exist_ok=True)
    readable = _clean_name(original, extension)
    name = f"{uuid.uuid4().hex}.{extension}" if secret_name else f"{uuid.uuid4().hex[:8]}_{readable}"
    (folder / name).write_bytes(data)
    return {"image_name": name, "dir_name": directory, "original_name": readable}
