"""Takes ordered quantities out of stock (Laravel `ProductStockService::deduct`). Never below zero."""

import re

from django.db.models import F, Value
from django.db.models.functions import Coalesce, Greatest

from apps.catalog.models import Product, ProductAttributeInventory, ProductVariant


def _left(field: str, quantity: int):
    return Greatest(Coalesce(F(field), Value(0)) - quantity, Value(0))


def _inventory_id(product_id: int, country_id: int, value_ids: set[int]) -> int | None:
    """The attribute inventory row of the chosen values: its sku holds all of them, else the single chosen value."""
    if not value_ids:
        return None
    rows = list(ProductAttributeInventory.objects.filter(product_id=product_id, is_deleted=False).order_by("id"))
    rows = [r for r in rows if r.country_id == country_id] or rows
    for row in rows:
        parts = {int(p) for p in re.split(r"[-_]", row.sku or "") if p.isdigit()}
        if row.sku and value_ids <= parts:
            return row.pk
    if len(value_ids) == 1:
        for row in rows:
            if row.attribute_value_id in value_ids:
                return row.pk
    return None


def deduct(product_id: int, variant_id: int | None, choices: list[tuple[int, int]], quantity: int, country_id: int):
    if quantity <= 0:
        return
    Product.objects.filter(pk=product_id).update(
        quantity=_left("quantity", quantity), total_quantity=_left("total_quantity", quantity)
    )
    if variant_id:
        ProductVariant.objects.filter(pk=variant_id, is_deleted=0).update(quantity=_left("quantity", quantity))
    inventory = _inventory_id(product_id, country_id, {value for _, value in choices})
    if inventory:
        ProductAttributeInventory.objects.filter(pk=inventory).update(quantity=_left("quantity", quantity))
