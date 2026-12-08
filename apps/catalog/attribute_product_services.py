"""Assigning an attribute to products from the attribute's own page (the "Add Item to list" box)."""

from django.db import transaction
from django.utils import timezone

from .models import Attribute, Product, ProductAttribute, ProductAttributeLink
from .product_scopes import products_visible_to
from .product_selectors import list_products

MAX_AT_ONCE = 100


class AttributeProductError(Exception):
    """A refusal the admin can read."""


def _attribute(attribute_id: int, country_id: int) -> Attribute:
    attribute = Attribute.objects.filter(pk=attribute_id, is_deleted=False, country_id=country_id).first()
    if attribute is None:
        raise AttributeProductError("Product attribute not found.")
    return attribute


def _product(user, product_id: int, country_id: int) -> Product:
    product = (
        Product.objects.filter(pk=product_id, is_deleted=False, country_id=country_id)
        .filter(products_visible_to(user))
        .first()
    )
    if product is None:
        raise AttributeProductError("Product not found.")
    return product


def assigned_product_ids(attribute_id: int) -> set[int]:
    """The products the attribute is on: by an assignment, or because a value of it was picked for the product."""
    linked = set(ProductAttributeLink.objects.filter(attribute_id=attribute_id).values_list("product_id", flat=True))
    valued = set(
        ProductAttribute.objects.filter(attribute_id=attribute_id, is_deleted=False).values_list(
            "product_id", flat=True
        )
    )
    return linked | valued


def search(user, *, attribute_id: int, country_id: int, params) -> tuple[list[dict], int]:
    """The products the user may see, matching what was typed, each marked whether the attribute is already on it."""
    _attribute(attribute_id, country_id)
    records, total = list_products(user=user, country_id=country_id, params=params)
    added = assigned_product_ids(attribute_id)
    for record in records:
        record["already_added"] = record["product_id"] in added
    return records, total


def add_many(user, *, attribute_id: int, product_ids: list[int], country_id: int) -> int:
    """Puts the attribute on every one of the products, or on none when one of them is not allowed (all or nothing).
    A product that already has it is left as it is. Returns how many were added."""
    attribute = _attribute(attribute_id, country_id)
    wanted = list(dict.fromkeys(product_ids))
    if not wanted or len(wanted) > MAX_AT_ONCE:
        raise AttributeProductError(f"Choose between 1 and {MAX_AT_ONCE} products.")
    products = [_product(user, product_id, country_id) for product_id in wanted]
    already = assigned_product_ids(attribute.pk)
    fresh = [p for p in products if p.pk not in already]
    if not fresh:
        raise AttributeProductError("These products already have the attribute.")
    now = timezone.now()
    with transaction.atomic():
        ProductAttributeLink.objects.bulk_create(
            [ProductAttributeLink(product=p, attribute=attribute, created_at=now) for p in fresh]
        )
    return len(fresh)


def remove(user, *, attribute_id: int, product_id: int, country_id: int) -> None:
    """Takes the attribute off the product: the assignment and the values picked for it."""
    attribute = _attribute(attribute_id, country_id)
    product = _product(user, product_id, country_id)
    ProductAttributeLink.objects.filter(product=product, attribute=attribute).delete()
    ProductAttribute.objects.filter(product=product, attribute=attribute).delete()
