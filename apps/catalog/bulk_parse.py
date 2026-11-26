"""Reading one row of the bulk upload (Laravel `parseBulkImportAttributePairs` and friends)."""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from apps.common.html import clean_html


@dataclass
class BulkRow:
    number: int  # the row number in the file, for messages
    country_id: int | None
    brand: str
    name: str
    code_type: str
    gtin: str
    mpn: str
    sku: str
    category_ids: list[int]
    price: Decimal
    fixed_discount: bool
    discount: int
    tax: float
    total_quantity: int
    quantity: int
    description: str
    specification: str
    keywords: list[str]
    attributes: list[tuple[str, str]] = field(default_factory=list)  # (attribute name, value name)
    meta_title: str = ""
    meta_description: str = ""


def parse_attribute_pairs(names: str, values: str) -> list[tuple[str, str]]:
    """`values` is "Color:Red,Blue;Size:L,XL". Without it, `names` may hold "Color:Red,Size:Large". When `names`
    also lists plain attribute names ("Color;Size"), only those attributes are read."""
    names, values = names.strip(), values.strip()
    plain = [n.strip() for n in re.split(r";" if ";" in names else ",", names) if n.strip() and ":" not in n]
    allowed = {n.lower() for n in plain}
    pairs: list[tuple[str, str]] = []
    if values:
        for index, group in enumerate(g.strip() for g in re.split(r"\s*;\s*", values)):
            if not group:
                continue
            if ":" in group:
                name, _, listed = (part.strip() for part in group.partition(":"))
            else:
                name, listed = (plain[index] if index < len(plain) else ""), group
            if not name or not listed or (allowed and name.lower() not in allowed):
                continue
            pairs += [(name, v.strip()) for v in listed.split(",") if v.strip()]
        return pairs
    if ":" in names:
        for segment in (s.strip() for s in names.split(",")):
            if ":" not in segment:
                continue
            name, _, value = (part.strip() for part in segment.partition(":"))
            if name and value and (not allowed or name.lower() in allowed):
                pairs.append((name, value))
    return pairs


def parse_keywords(text: str, pairs: list[tuple[str, str]]) -> list[str]:
    """The keywords column, else the attribute values. Duplicates (any case) are dropped."""
    parts = (
        [k.strip().rstrip(":").strip() for k in re.split(r"\s*[,;]\s*", text.strip())]
        if text.strip()
        else [v.strip().rstrip(":").strip() for _, v in pairs]
    )
    seen, out = set(), []
    for part in parts:
        if part and part.lower() not in seen:
            seen.add(part.lower())
            out.append(part)
    return out


def _number(text: str, default=0):
    try:
        return Decimal(text.strip()) if text.strip() else Decimal(default)
    except InvalidOperation:
        return None


def parse_row(cells: dict[str, str], number: int) -> BulkRow | str | None:
    """A BulkRow, a message when the row is wrong, or None for an empty line."""
    name, sku = cells.get("product_name", "").strip(), cells.get("product_sku", "").strip()
    if not name and not sku:
        return None
    price, discount, tax = (
        _number(cells.get("price", "")),
        _number(cells.get("discount", "")),
        _number(cells.get("tax_on_product", "")),
    )
    total, minimum = _number(cells.get("quantity", "")), _number(cells.get("min_quantity", ""))
    for label, value in (
        ("price", price),
        ("discount", discount),
        ("tax_on_product", tax),
        ("quantity", total),
        ("min_quantity", minimum),
    ):
        if value is None or value < 0:
            return f"Row {number}: {label} must be a number of 0 or more."
    category_ids = []
    for part in (p.strip() for p in cells.get("category_id", "").split(",")):
        if part and not part.isdigit():
            return f"Row {number}: category_id must be numbers separated by commas."
        if part:
            category_ids.append(int(part))
    country = cells.get("country_id", "").strip()
    pairs = parse_attribute_pairs(cells.get("attributes", ""), cells.get("values", ""))
    return BulkRow(
        number=number,
        country_id=int(country) if country.isdigit() else None,
        brand=cells.get("brand", "").strip(),
        name=name,
        code_type=cells.get("product_code_type", "").strip(),
        gtin=cells.get("gtin", "").strip(),
        mpn=cells.get("mpn", "").strip(),
        sku=sku,
        category_ids=category_ids,
        price=price,
        fixed_discount=cells.get("discount_type", "").strip().lower() in ("fix", "fixed"),
        discount=int(discount),
        tax=float(tax),
        total_quantity=int(total),
        quantity=int(minimum),
        description=clean_html(cells.get("product_description", "").strip()),
        specification=clean_html(cells.get("product_specification", "").strip()),
        keywords=parse_keywords(cells.get("keywords", ""), pairs),
        attributes=pairs,
        meta_title=cells.get("meta_title", "").strip(),
        meta_description=cells.get("meta_description", "").strip(),
    )
