"""Checking what the category form sends. Messages are Laravel's ("The category name field is required.")."""

from dataclasses import asdict, dataclass, field

from apps.common.html import clean_html, has_content


@dataclass
class CategoryInput:
    category_name: str
    description: str
    image_name: str
    dir_name: str
    attribute_ids: list[int]
    status: bool
    parent_id: int | None = None
    features: list[str] = field(default_factory=list)
    meta_title: str = ""
    meta_keywords: list[str] = field(default_factory=list)
    meta_description: str = ""
    from_language: str = "en"

    def as_dict(self) -> dict:
        return asdict(self)


def _text(data, key: str) -> str:
    return str(data.get(key) or "").strip()


MAX_RICH_HTML = 50_000


def _strings(value) -> list[str]:
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def parse_category_input(data, *, status_required: bool) -> CategoryInput | str:
    """The cleaned input, or the first problem as a message."""
    if not _text(data, "category_name"):
        return "The category name field is required."
    if len(_text(data, "category_name")) > 255:
        return "The category name may not be greater than 255 characters."
    raw_attributes = data.get("attribute_id")
    if not isinstance(raw_attributes, list):
        return "The attribute id field is required." if not raw_attributes else "The attribute id must be an array."
    if not raw_attributes:
        return "The attribute id field is required."
    if not has_content(_text(data, "description")):  # an editor left empty is `<p></p>`
        return "The description field is required."
    if len(_text(data, "description")) > MAX_RICH_HTML:
        return "The description is too long."
    if not _text(data, "image_name"):
        return "The image name field is required."
    if len(_text(data, "image_name")) > 1000:
        return "The image name may not be greater than 1000 characters."
    if not _text(data, "dir_name"):
        return "The dir name field is required."
    if status_required and data.get("status") in (None, ""):
        return "The status field is required."
    if "features" in data and data["features"] not in (None, "") and not isinstance(data["features"], list):
        return "The features must be an array."
    try:
        attribute_ids = [int(a) for a in raw_attributes]
        parent = int(data.get("parent_id") or 0) or None
    except (TypeError, ValueError):
        return "The attribute id and parent id must be numbers."
    keywords = data.get("meta_keywords")
    return CategoryInput(
        category_name=_text(data, "category_name"),
        description=clean_html(_text(data, "description")),
        image_name=_text(data, "image_name"),
        dir_name=_text(data, "dir_name"),
        attribute_ids=attribute_ids,
        status=str(data.get("status")).lower() in ("1", "true"),
        parent_id=parent,
        features=_strings(data.get("features")),
        meta_title=_text(data, "meta_title"),
        meta_keywords=_strings(keywords) if isinstance(keywords, list) else _strings([keywords] if keywords else []),
        meta_description=_text(data, "meta_description"),
        from_language=_text(data, "from_language") or "en",
    )
