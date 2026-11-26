"""Which attributes and values a country sees. Shared by the attribute and the attribute value lists."""

from django.db.models import Exists, OuterRef, Q

from .models import AttributeValue, ProductAttribute


def attribute_in_country(country_id: int) -> Q:
    """Attributes with no country, or this country, or that have a value or a product in this country."""
    used_by_product = ProductAttribute.objects.filter(
        attribute=OuterRef("pk"), is_deleted=False, product__is_deleted=False, product__country_id=country_id
    )
    has_value = AttributeValue.objects.filter(attribute=OuterRef("pk"), is_deleted=False).filter(
        Q(country_id=country_id) | Q(country__isnull=True)
    )
    return Q(country_id=country_id) | Q(country__isnull=True) | Q(Exists(has_value)) | Q(Exists(used_by_product))


def value_in_country(country_id: int) -> Q:
    """Values with no country, or this country, or used by a product in this country."""
    used = ProductAttribute.objects.filter(
        attribute_value=OuterRef("pk"), is_deleted=False, product__is_deleted=False, product__country_id=country_id
    )
    return Q(country_id=country_id) | Q(country__isnull=True) | Q(Exists(used))
