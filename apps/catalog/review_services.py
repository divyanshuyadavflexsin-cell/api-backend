"""Writing a product review (storefront Phase 5).

Closed holes of Laravel `addProductReview`:
- anybody could review any product: now only a shopper who was handed the product (or one of its variants);
- `review_id` updated ANY review: now only the shopper's own;
- the rating was not checked: now a whole number from 1 to 5;
- a second review call made a second row: now the shopper's review of a product (in one language) is updated;
- photo and video links went into the page as they came: now only http(s) links or relative file paths, with limits;
- `image`, `video` and `feature_rating` were PHP-serialized (a data-loss and code-execution risk when read back):
  they are stored as JSON (both forms are read).
"""

import json
import re

from django.utils import timezone

from apps.common.storefront import clean_text, number_or_none

from . import review_selectors as reads
from .models import Product, Review

MAX_TITLE = 255
MAX_TEXT = 5000
MAX_USERNAME = 100
MAX_LINKS = 10
MAX_LINK = 500
MAX_FEATURES = 20
MAX_FEATURE_NAME = 100
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


class ReviewError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def clean_rating(raw) -> str | None:
    """ "1" to "5" for a whole number in that range, else None."""
    number = number_or_none(raw)
    if number is None or number != number.to_integral_value() or not 1 <= number <= 5:
        return None
    return str(int(number))


def clean_links(raw) -> list[str] | None:
    """A list of http(s) links or relative paths (at most MAX_LINKS), or None when the value is not acceptable."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_LINKS:
        return None
    out = []
    for item in raw:
        text = clean_text(item).strip() if isinstance(item, str) else ""
        if not text or len(text) > MAX_LINK:
            return None
        if _SCHEME.match(text) and not text.lower().startswith(("http://", "https://")):
            return None  # javascript:, data: ...
        out.append(text)
    return out


def clean_features(raw) -> list[dict] | None:
    """[{name, rating 0-5}] or None when the value is not acceptable."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_FEATURES:
        return None
    out = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            return None
        name = clean_text(item["name"]).strip()
        score = number_or_none(item.get("rating") or 0)
        if not name or len(name) > MAX_FEATURE_NAME or score is None:
            return None
        if score != score.to_integral_value() or not 0 <= score <= 5:
            return None
        out.append({"name": name, "rating": int(score)})
    return out


def save_review(
    user,
    *,
    product_id: int,
    language_id: int,
    title: str,
    description: str,
    rating: str,
    username: str,
    images: list[str],
    videos: list[str],
    features: list[dict],
    review_id: int | None,
) -> bool:
    """Adds the review, or updates the shopper's own one. Returns True when a new review was added."""
    if not Product.objects.filter(pk=product_id, is_deleted=False).exists():
        raise ReviewError("Product not found")
    if reads.bought_item(user, product_id) is None:
        raise ReviewError("User did not purchase this product")
    if review_id:
        target = reads.own_review(user, review_id)
        if target is None or target.product_id != product_id:
            raise ReviewError("Review not found.")
    else:
        target = reads.existing_review(user, product_id, language_id)
    values = {
        "title": title,
        "review": description,
        "rating": rating,
        "username": username,
        "image": json.dumps(images, ensure_ascii=False),
        "video": json.dumps(videos, ensure_ascii=False),
        "feature_rating": json.dumps(features, ensure_ascii=False),
        "updated_at": timezone.now(),
    }
    if target is not None:
        for field, value in values.items():
            setattr(target, field, value)
        target.save(update_fields=list(values))
        return False
    Review.objects.create(
        user=user, product_id=product_id, language_id=language_id, created_at=values["updated_at"], **values
    )
    return True
