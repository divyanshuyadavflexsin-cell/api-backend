"""The inventory of a product: one line for every combination of its attribute values (Laravel
`InventoryManagementController` plus a 680 line Angular screen that built the combinations and guessed which saved
row belonged to which, by parsing the SKU).

Here the server builds the combinations once, and saved inventory is matched by the attribute values it holds.
"""

import itertools
import re

from apps.common.files import inline_or_stored_image_url

from .models import (
    AttributeDescription,
    AttributeValueDescription,
    Product,
    ProductAttribute,
    ProductAttributeInventory,
    ProductAttributeInventoryImage,
    ProductDescription,
)
from .product_attribute_selectors import _names

MAX_COMBINATIONS = 500  # a product with many attributes would otherwise list thousands of lines


class TooManyCombinations(ValueError):
    pass


def attribute_groups(product_id: int, language_id: int) -> list[dict]:
    """The product's attributes with the values it has, by attribute id."""
    links = list(
        ProductAttribute.objects.filter(product_id=product_id, is_deleted=False)
        .exclude(attribute_value_id=0)
        .order_by("attribute_id", "attribute_value_id")
        .values_list("attribute_id", "attribute_value_id")
    )
    attribute_names = _names(AttributeDescription, "attribute_name", "attribute_id", {a for a, _ in links}, language_id)
    value_names = _names(
        AttributeValueDescription, "attribute_value_name", "attribute_value_id", {v for _, v in links}, language_id
    )
    groups: dict[int, dict] = {}
    for attribute_id, value_id in links:
        group = groups.setdefault(
            attribute_id,
            {"attribute_id": attribute_id, "attribute_name": attribute_names.get(attribute_id, ""), "values": []},
        )
        if value_id not in [v["attribute_value_id"] for v in group["values"]]:
            group["values"].append(
                {"attribute_value_id": value_id, "attribute_value_name": value_names.get(value_id, "")}
            )
    return list(groups.values())


def combinations_of(groups: list[dict]) -> list[list[dict]]:
    """Every way to pick one value of each attribute, as lists of {attribute_id, attribute_value_id, names}."""
    if not groups:
        return []
    total = 1
    for g in groups:
        total *= len(g["values"])
    if total > MAX_COMBINATIONS:
        raise TooManyCombinations(f"This product has {total} combinations; at most {MAX_COMBINATIONS} can be managed.")
    options = [
        [
            {
                "attribute_id": g["attribute_id"],
                "attribute_name": g["attribute_name"],
                "attribute_value_id": v["attribute_value_id"],
                "attribute_value_name": v["attribute_value_name"],
            }
            for v in g["values"]
        ]
        for g in groups
    ]
    return [list(combo) for combo in itertools.product(*options)]


def _value_set(combo: list[dict]) -> frozenset[int]:
    return frozenset(item["attribute_value_id"] for item in combo)


def legacy_values(sku: str | None, count: int, allowed: set[int]) -> frozenset[int]:
    """Old rows keep only their first value; the rest are the numbers at the end of the SKU ("SKU-10-13-16")."""
    numbers = [int(p) for p in re.split(r"-", sku or "") if p.isdigit()]
    tail = numbers[-count:] if count else []
    return frozenset(tail) if len(tail) == count and set(tail) <= allowed else frozenset()


def saved_by_values(
    product_id: int, country_id: int, groups: list[dict]
) -> dict[frozenset[int], ProductAttributeInventory]:
    rows = list(
        ProductAttributeInventory.objects.filter(product_id=product_id, country_id=country_id, is_deleted=False)
        .prefetch_related("combination")
        .order_by("id")
    )
    allowed = {v["attribute_value_id"] for g in groups for v in g["values"]}
    out: dict[frozenset[int], ProductAttributeInventory] = {}
    for row in rows:
        values = frozenset(c.attribute_value_id for c in row.combination.all())
        if not values:
            values = legacy_values(row.sku, len(groups), allowed)
        if values:
            out.setdefault(values, row)
    return out


def _images(inventory_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    rows = ProductAttributeInventoryImage.objects.filter(inventory_id__in=inventory_ids, is_deleted=False).order_by(
        "sort_order", "id"
    )
    for img in rows:
        out.setdefault(img.inventory_id, []).append(
            {
                "id": img.pk,
                "image_name": img.image_name,
                "dir_name": img.dir_name,
                "image_url": inline_or_stored_image_url(img.image_name, img.dir_name, img.image_data, img.image_mime),
            }
        )
    return out


def inventory_overview(*, product: Product, country_id: int, language_id: int) -> dict:
    """The product and a line for each combination, filled in from what was saved."""
    groups = attribute_groups(product.pk, language_id)
    combos = combinations_of(groups)
    saved = saved_by_values(product.pk, country_id, groups)
    images = _images([r.pk for r in saved.values()])
    name = (
        ProductDescription.objects.filter(product=product)
        .order_by("language_id")
        .values_list("product_name", flat=True)
    )
    sku = product.product_sku or f"P{product.pk}"
    lines = []
    for combo in combos:
        row = saved.get(_value_set(combo))
        ordered = sorted(item["attribute_value_id"] for item in combo)
        lines.append(
            {
                "attributes": combo,
                "id": row.pk if row else None,
                "sku": row.sku if row and row.sku else f"{sku}-{'-'.join(map(str, ordered))}",
                "price": f"{row.price:.2f}" if row else (f"{product.price:.2f}" if product.price is not None else ""),
                "special_price": f"{row.special_price:.2f}" if row and row.special_price is not None else "",
                "quantity": row.quantity if row else None,
                "total_quantity": row.total_quantity if row else None,
                "status": int(row.status) if row else 1,
                "images": images.get(row.pk, []) if row else [],
            }
        )
    return {
        "product": {
            "id": product.pk,
            "product_name": next(iter(name), ""),
            "product_sku": product.product_sku,
            "price": f"{product.price:.2f}" if product.price is not None else None,
        },
        "combinations": lines,
    }
