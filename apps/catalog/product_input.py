"""Checking what the product form sends. The messages are Laravel's ("The product name field is required.")."""

import json
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from apps.common.html import clean_html, has_content

MAX_RICH_HTML = 50_000  # a description is a few paragraphs; this only stops a pasted book


@dataclass
class ProductInput:
    category_id: int | None
    store_id: int
    product_name: str
    product_description: str
    featured_image_name: str
    images: list[dict]  # [{"name": ..., "dir": ...}], the first one is the featured image
    price: Decimal | None
    quantity: int | None
    total_quantity: int | None = None
    product_sku: str = ""
    gtin: str = ""
    brand: str = ""
    mpn: str = ""
    product_code_type: str = ""
    product_code: str = ""
    tax_on_product: float | None = None
    keywords: list[str] = field(default_factory=list)
    discount: int | None = None
    discount_type: int | None = None
    specification: str = ""
    meta_title: str = ""
    meta_description: str = ""
    featured_dir_name: str = ""
    attributes: list[tuple[int, int]] = field(default_factory=list)  # (attribute id, value id)
    from_language: str = "en"

    def as_dict(self) -> dict:
        return asdict(self)


def _text(data, key: str) -> str:
    return str(data.get(key) or "").strip()


def _rich(data, key: str) -> str:
    """Text from a rich text editor: the HTML it can make, cleaned (no scripts, handlers or styles)."""
    return clean_html(_text(data, key))


def _list(value) -> list:
    """A list from a list or from JSON text (the old form sometimes sent arrays as strings)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def _int(value) -> int | None:
    try:
        return int(value) if str(value).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _images(value) -> list[dict]:
    """Pictures as names, or as {"image_name", "dir_name"} when each lives in its own folder."""
    out = []
    for item in _list(value):
        name, folder = (item.get("image_name"), item.get("dir_name")) if isinstance(item, dict) else (item, "")
        if str(name or "").strip():
            out.append({"name": str(name).strip(), "dir": str(folder or "").strip()})
    return out


def parse_product_input(data, *, creating: bool, draft: bool = False) -> ProductInput | str:
    """The cleaned input, or the first problem as a message.

    A draft ("save for later") only needs a name and a store; whatever else was filled in is still checked."""
    if draft:
        required = [("product_name", "product name"), ("store_id", "store id")]
    else:
        required = [
            ("category_id", "category id"),
            ("product_name", "product name"),
            *([("product_sku", "product sku")] if creating else []),
            ("featured_image_name", "featured image name"),
            ("product_description", "product description"),
            ("price", "price"),
            ("quantity", "quantity"),
            *([("total_quantity", "total quantity")] if creating else []),
            ("store_id", "store id"),
        ]
    for key, label in required:
        if not _text(data, key) and data.get(key) != 0:
            return f"The {label} field is required."
    for key, label in (
        ("product_description", "product description"),
        ("product_specification", "product specification"),
    ):
        written = _text(data, key)
        if len(written) > MAX_RICH_HTML:
            return f"The {label} is too long."
        if written and not has_content(written):  # an editor left empty is `<p></p>`
            if key == "product_description" and not draft:
                return f"The {label} field is required."
            data = {**data, key: ""}
    images = _images(data.get("image_name"))
    if not images and not draft:
        return "The image name field is required."

    price = None
    if _text(data, "price") or not draft:
        try:
            price = Decimal(_text(data, "price"))
        except (InvalidOperation, ValueError):
            return "The price must be a number."
        if price < 0:
            return "The price must be at least 0."
    category_id, store_id, quantity = (
        _int(data.get("category_id")),
        _int(data.get("store_id")),
        _int(data.get("quantity")),
    )
    if store_id is None or (category_id is None and (not draft or _text(data, "category_id"))):
        return "The category id and store id must be numbers."
    if (quantity is None and not draft) or (quantity is not None and quantity < 0):
        return "The quantity must be a whole number."
    total = _int(data.get("total_quantity"))
    if (creating and not draft and (total is None or total < 0)) or (total is not None and total < 0):
        return "The total quantity must be a whole number."
    discount = _int(data.get("discount"))
    if discount is not None and discount < 0:
        return "The discount must be at least 0."

    attributes: list[tuple[int, int]] = []
    for item in _list(data.get("product_attribute")):
        if not isinstance(item, dict):
            continue
        attribute_id, value_id = _int(item.get("attribute_id")), _int(item.get("attribute_value_id"))
        if attribute_id and value_id and (attribute_id, value_id) not in attributes:
            attributes.append((attribute_id, value_id))

    try:
        tax = float(data["tax_on_product"]) if _text(data, "tax_on_product") else None
    except ValueError:
        return "The tax on product must be a number."
    return ProductInput(
        category_id=category_id,
        store_id=store_id,
        product_name=_text(data, "product_name"),
        product_description=_rich(data, "product_description"),
        featured_image_name=_text(data, "featured_image_name") or (images[0]["name"] if images else ""),
        images=images,
        price=price,
        quantity=quantity,
        total_quantity=total,
        product_sku=_text(data, "product_sku"),
        gtin=_text(data, "gtin"),
        brand=_text(data, "brand"),
        mpn=_text(data, "mpn"),
        product_code_type=_text(data, "product_code_type"),
        product_code=_text(data, "product_code"),
        tax_on_product=tax,
        keywords=[str(k).strip() for k in _list(data.get("product_keyword")) if str(k).strip()],
        discount=discount,
        discount_type=_int(data.get("discount_type")),
        specification=_rich(data, "product_specification"),
        meta_title=_text(data, "meta_title"),
        meta_description=_text(data, "meta_description"),
        featured_dir_name=_text(data, "featured_dir_name"),
        attributes=attributes,
        from_language=_text(data, "from_language") or "en",
    )
