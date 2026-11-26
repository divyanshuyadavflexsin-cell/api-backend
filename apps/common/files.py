"""Public URLs of uploaded files, built the way the Laravel API built them (one place for every response)."""

import re

from django.conf import settings

_ABSOLUTE = re.compile(r"^https?://", re.IGNORECASE)


def _clean(path: str | None) -> str:
    return (path or "").replace("\\", "/").strip("/")


def _public(path: str) -> str:
    return f"{settings.PUBLIC_FILES_BASE_URL.rstrip('/')}/{path.lstrip('/')}"


def stored_file_url(file_name: str | None, dir_name: str | None, *, fallback_dir: str = "images") -> str | None:
    """A full URL stays. `store_documents` files are served from /storage, the rest from /<fallback_dir>."""
    name = (file_name or "").strip()
    if not name:
        return None
    if _ABSOLUTE.match(name):
        return name
    directory, name = _clean(dir_name), name.replace("\\", "/").lstrip("/")
    if name.startswith("store_documents/"):
        return _public(f"storage/{name}")
    if directory == "store_documents" or directory.startswith("store_documents/"):
        return _public(f"storage/{directory}/{name.rsplit('/', 1)[-1]}")
    if directory:
        return _public(f"{fallback_dir}/{directory}/{name}")
    return _public(f"{fallback_dir}/{name}")


def storage_file_url(path: str | None) -> str | None:
    """A file kept under the public `storage` folder by its relative path (Laravel `asset('storage/' . $path)`)."""
    name = (path or "").strip()
    if not name:
        return None
    return name if _ABSOLUTE.match(name) else _public(f"storage/{_clean(name)}")


def profile_image_url(image_name: str | None, dir_name: str | None) -> str | None:
    """Laravel `buildProfileImageUrl`: pictures without a folder are in /uploads/profile."""
    return (
        stored_file_url(image_name, dir_name, fallback_dir="uploads/profile")
        if not _clean(dir_name)
        else (stored_file_url(image_name, dir_name))
    )


def inline_or_stored_image_url(image_name, dir_name, image_data, image_mime) -> str:
    """Laravel `buildAttributeValueImageUrl`: a link, else the picture in the row (data URL), else a path."""
    name = (image_name or "").strip()
    if _ABSOLUTE.match(name):
        return name
    encoded = re.sub(r"\s+", "", image_data or "")
    if encoded:
        return f"data:{image_mime or 'image/jpeg'};base64,{encoded}"
    return stored_file_url(name, dir_name) or ""
