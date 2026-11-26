"""Pictures sent as text (base64) or as a link, checked before they are stored."""

import base64
import binascii
import re
import time
import uuid
from io import BytesIO

from PIL import Image, UnidentifiedImageError

MAX_BYTES = 10 * 1024 * 1024  # as in Laravel
_FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "GIF": ("image/gif", "gif"),
    "WEBP": ("image/webp", "webp"),
}
_LINK = re.compile(r"^https?://", re.IGNORECASE)
_DATA_URL = re.compile(r"^data:[^;,]+;base64,", re.IGNORECASE)


class ImageError(ValueError):
    """A message that is safe to show to the person who sent the picture."""


def parse_image(raw: str | None, *, name: str | None = None) -> dict | None:
    """Turns what the form sent into the columns to store, or None when no picture was sent.

    Returns {"image_name", "dir_name", "image_data" (base64), "image_mime"}. A link is kept as a link. The messages
    are Laravel's. Only JPEG, PNG, GIF and WEBP are accepted, and a decompression bomb is refused like any bad image.
    """
    text = (raw or "").strip()
    if not text:
        return None
    if _LINK.match(text):
        return {"image_name": text, "dir_name": "", "image_data": None, "image_mime": None}

    encoded = re.sub(r"\s+", "", _DATA_URL.sub("", text))
    try:
        binary = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
    except (binascii.Error, ValueError):
        binary = b""
    if not binary:
        raise ImageError("Invalid or empty image string.")
    if len(binary) > MAX_BYTES:
        raise ImageError("Image must not exceed 10MB.")
    try:
        with Image.open(BytesIO(binary)) as image:
            image.verify()
            kind = image.format
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise ImageError("Image string is not a valid image.") from None
    if kind not in _FORMATS:
        raise ImageError("Image string is not a valid image.")

    mime, extension = _FORMATS[kind]
    return {
        "image_name": (name or "").strip() or f"{int(time.time())}_{uuid.uuid4().hex}.{extension}",
        "dir_name": "",
        "image_data": base64.b64encode(binary).decode(),
        "image_mime": mime,
    }
