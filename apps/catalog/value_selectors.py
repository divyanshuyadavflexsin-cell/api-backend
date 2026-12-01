"""Reading attribute values (Laravel `NewProductController@GetAttributeValue`) and the plain product list."""

from django.db.models import F, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import inline_or_stored_image_url
from apps.common.search import words_match
from apps.locations.models import Language

from .models import (
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductDescription,
)
from .scopes import value_in_country

# Laravel built the ORDER BY from whatever the browser sent. Only these are accepted, the rest sort by id.
SORTABLE = {"id", "created_at", "updated_at", "attribute_value_name", "attribute_name", "product_name", "brand"}


def value_queryset(
    *, country_id: int, language_id: int, keyword: str = "", attribute_id: int | None = None
) -> QuerySet:
    qs = (
        AttributeValue.objects.filter(is_deleted=False)
        .filter(value_in_country(country_id))
        .select_related("product")
        .annotate(
            attribute_value_name=Subquery(
                AttributeValueDescription.objects.filter(
                    attribute_value=OuterRef("pk"), language_id=language_id
                ).values("attribute_value_name")[:1]
            ),
            attribute_name=Subquery(
                AttributeDescription.objects.filter(attribute=OuterRef("attribute_id"), language_id=language_id).values(
                    "attribute_name"
                )[:1]
            ),
            product_name=Subquery(
                ProductDescription.objects.filter(product=OuterRef("product_id"), language_id=language_id).values(
                    "product_name"
                )[:1]
            ),
        )
        .filter(attribute_value_name__isnull=False)  # a value needs a description in this language
    )
    if attribute_id:
        qs = qs.filter(attribute_id=attribute_id)
    if keyword:
        qs = qs.filter(words_match(keyword, "attribute_value_name", "attribute_name"))
    return qs


def list_values(
    *, country_id: int, language_id: int, params: ListParams, attribute_id: int | None = None
) -> tuple[list[dict], int]:
    qs = value_queryset(
        country_id=country_id, language_id=language_id, keyword=params.keyword, attribute_id=attribute_id
    )
    total = qs.count()  # Laravel loaded every row just to count them
    column = params.order_by if params.order_by in SORTABLE else "id"
    column = "product__brand" if column == "brand" else column
    page = qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
        params.offset : params.offset + params.per_page
    ]
    return [_record(v) for v in page], total


def _record(v: AttributeValue) -> dict:
    product = v.product if v.product_id and v.product and not v.product.is_deleted else None
    name = v.product_name or "" if product else ""
    return {
        "id": v.pk,
        "attribute_id": v.attribute_id,
        "product_id": v.product_id,
        "country_id": v.country_id,
        "image_name": v.image_name,
        "dir_name": v.dir_name,
        "image_mime": v.image_mime,
        "is_deleted": int(v.is_deleted),
        "created_at": laravel_datetime(v.created_at),
        "updated_at": laravel_datetime(v.updated_at),
        "attribute_value_id": v.pk,
        "attribute_value_name": v.attribute_value_name,
        "attribute_name": v.attribute_name or "",
        "product_name": name,
        "gtin": (product.gtin or "") if product else "",
        "products": [
            {
                "product_id": product.pk,
                "product_name": name,
                "brand": product.brand or "",
                "gtin": product.gtin or "",
                "mpn": product.mpn or "",
                "sku": product.product_sku or "",
            }
        ]
        if product
        else [],
        "image_url": inline_or_stored_image_url(v.image_name, v.dir_name, v.image_data, v.image_mime),
    }


def basic_products(*, country_id: int, language_id: int, keyword: str = "") -> list[dict]:
    """Every product of the country as {product_id, gtin, product_name}: the picker in the value form."""
    english = Language.objects.filter(language_code="en").values_list("pk", flat=True).first() or 1

    def name_in(language: int):
        return Subquery(
            ProductDescription.objects.filter(product=OuterRef("pk"), language_id=language).values("product_name")[:1]
        )

    qs = Product.objects.filter(is_deleted=False, country_id=country_id).annotate(
        name=Coalesce(name_in(language_id), name_in(english))
    )
    if keyword:
        match = Q(name__icontains=keyword) | Q(gtin__icontains=keyword)
        qs = qs.filter(match | Q(pk=int(keyword))) if keyword.isdigit() else qs.filter(match)
    return [
        {"product_id": pk, "gtin": gtin, "product_name": name}
        for pk, gtin, name in qs.order_by("-pk").values_list("pk", "gtin", F("name"))
    ]
