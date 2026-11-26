"""Saving the inventory of a product (Laravel `InventoryManagementController@manageInventory`)."""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from .inventory_selectors import legacy_values
from .models import (
    AttributeValue,
    Product,
    ProductAttributeInventory,
    ProductAttributeInventoryImage,
    ProductInventoryValue,
)
from .product_scopes import products_visible_to

MAX_IMAGES = 5


class InventoryError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def _decimal(value, label: str, *, required: bool) -> Decimal | None:
    if value in (None, ""):
        if required:
            raise InventoryError(f"The {label} field is required.")
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise InventoryError(f"The {label} must be a number.") from None
    if number < 0:
        raise InventoryError(f"The {label} must be at least 0.")
    return number


def _whole(value, label: str, *, required: bool) -> int | None:
    if value in (None, ""):
        if required:
            raise InventoryError(f"The {label} field is required.")
        return None
    try:
        number = int(str(value))
    except ValueError:
        raise InventoryError(f"The {label} must be a whole number.") from None
    if number < 0:
        raise InventoryError(f"The {label} must be at least 0.")
    return number


def clean_item(raw: dict) -> dict:
    """One line of the inventory form, checked."""
    attributes = [
        (int(a["attribute_id"]), int(a["attribute_value_id"]))
        for a in raw.get("attributes") or []
        if str(a.get("attribute_id", "")).isdigit() and str(a.get("attribute_value_id", "")).isdigit()
    ]
    if not attributes:
        raise InventoryError("Each inventory line needs its attribute values.")
    sku = str(raw.get("sku") or "").strip()
    if not sku:
        raise InventoryError("The sku field is required.")
    if len(sku) > 255:
        raise InventoryError("The sku may not be greater than 255 characters.")
    images = [
        {"name": str(i.get("image_name") or "").strip(), "dir": str(i.get("dir_name") or "").strip()}
        for i in (raw.get("images") or [])[:MAX_IMAGES]
        if isinstance(i, dict) and str(i.get("image_name") or "").strip()
    ]
    if len(raw.get("images") or []) > MAX_IMAGES:
        raise InventoryError(f"At most {MAX_IMAGES} images are allowed.")
    quantity = _whole(raw.get("quantity"), "quantity", required=True)
    return {
        "id": int(raw["id"]) if str(raw.get("id") or "").isdigit() else None,
        "attributes": attributes,
        "sku": sku,
        "price": _decimal(raw.get("price"), "price", required=True),
        "special_price": _decimal(raw.get("special_price"), "special price", required=False),
        "quantity": quantity,
        "total_quantity": _whole(raw.get("total_quantity"), "total quantity", required=False) or quantity,
        "status": str(raw.get("status", 1)).lower() in ("1", "true"),
        "images": images,
    }


def _check_values(items: list[dict]) -> None:
    pairs = {pair for item in items for pair in item["attributes"]}
    found = set(
        AttributeValue.objects.filter(pk__in=[v for _, v in pairs], is_deleted=False).values_list("pk", "attribute_id")
    )
    for attribute_id, value_id in pairs:
        if (value_id, attribute_id) not in found:
            raise InventoryError(f"Attribute value {value_id} not found.")


def _find_row(live, item: dict, country_id: int) -> ProductAttributeInventory | None:
    """The saved line of this combination: by id, else the one that holds the same attribute values."""
    if item["id"] and (row := live.filter(pk=item["id"]).first()):
        return row
    wanted = frozenset(v for _, v in item["attributes"])
    for row in live.filter(country_id=country_id).prefetch_related("combination").order_by("id"):
        held = frozenset(c.attribute_value_id for c in row.combination.all()) or legacy_values(
            row.sku, len(wanted), set(wanted)
        )
        if held == wanted:
            return row
    return None


@transaction.atomic
def save_inventory(*, user, product_id: int, country_id: int, items: list[dict]) -> int:
    """Creates or updates one inventory line per item (matched by id, else by SKU). Returns how many were saved."""
    product = Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(user)).first()
    if product is None:
        raise InventoryError("Product not found.")
    cleaned = [clean_item(item) for item in items]
    if not cleaned:
        raise InventoryError("The inventories field is required.")
    skus = [c["sku"] for c in cleaned]
    if len(set(skus)) != len(skus):
        raise InventoryError("Each combination needs its own SKU.")
    _check_values(cleaned)

    now = timezone.now()
    live = ProductAttributeInventory.objects.filter(product=product, is_deleted=False)
    for item in cleaned:
        row = _find_row(live, item, country_id)
        other = live.filter(sku=item["sku"], country_id=country_id).exclude(pk=row.pk if row else None).exists()
        if other:
            raise InventoryError(f"The SKU {item['sku']} is already used by another combination of this product.")
        first_attribute, first_value = item["attributes"][0]
        first_image = item["images"][0] if item["images"] else None
        fields = {
            "sku": item["sku"],
            "price": item["price"],
            "special_price": item["special_price"],
            "quantity": item["quantity"],
            "total_quantity": item["total_quantity"],
            "status": item["status"],
            "country_id": country_id,
            "attribute_id": first_attribute,
            "attribute_value_id": first_value,
            "updated_at": now,
        }
        if first_image:
            fields.update(image_name=first_image["name"], dir_name=first_image["dir"], image_data=None)
        elif item["images"] == [] and row is not None:
            fields.update(image_name="", dir_name="", image_data=None)
        if row is None:
            row = ProductAttributeInventory.objects.create(
                product=product, created_at=now, **{"image_name": "", "dir_name": ""} | fields
            )
        else:
            for column, value in fields.items():
                setattr(row, column, value)
            row.save()
        ProductInventoryValue.objects.filter(inventory=row).delete()
        ProductInventoryValue.objects.bulk_create(
            [ProductInventoryValue(inventory=row, attribute_id=a, attribute_value_id=v) for a, v in item["attributes"]]
        )
        ProductAttributeInventoryImage.objects.filter(inventory=row).delete()
        ProductAttributeInventoryImage.objects.bulk_create(
            [
                ProductAttributeInventoryImage(
                    inventory=row,
                    image_name=img["name"],
                    dir_name=img["dir"],
                    sort_order=index,
                    created_at=now,
                    updated_at=now,
                )
                for index, img in enumerate(item["images"])
            ]
        )
    return len(cleaned)
