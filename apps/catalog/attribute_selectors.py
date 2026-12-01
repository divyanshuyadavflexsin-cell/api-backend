"""Reading attributes (Laravel `NewProductController@GetAttribute`), without a query per row."""

from django.db.models import OuterRef, Q, QuerySet, Subquery

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import inline_or_stored_image_url
from apps.common.search import words_match

from .models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductAttribute,
    ProductDescription,
)
from .scopes import attribute_in_country, value_in_country

# Columns an admin may sort by. Laravel prefixed whatever it received with "attributes.", so sorting by the
# name (which lives in another table) always failed. Unknown columns fall back to the id.
SORTABLE = {"id", "type", "sort_order", "created_at", "updated_at", "attribute_name"}


def _name_of(language_id: int):
    return Subquery(
        AttributeDescription.objects.filter(attribute=OuterRef("pk"), language_id=language_id).values("attribute_name")[
            :1
        ]
    )


def attribute_queryset(
    *, country_id: int, language_id: int, keyword: str = "", attribute_id: int | None = None
) -> QuerySet:
    qs = Attribute.objects.filter(is_deleted=False).filter(attribute_in_country(country_id))
    qs = qs.annotate(attribute_name=_name_of(language_id)).filter(words_match(keyword, "attribute_name"))
    return qs.filter(pk=attribute_id) if attribute_id else qs


def list_attributes(
    *, country_id: int, language_id: int, params: ListParams, attribute_id: int | None = None
) -> tuple[list[dict], int]:
    """One page of attributes, each with its values and linked product. Returns (records, total)."""
    qs = attribute_queryset(
        country_id=country_id, language_id=language_id, keyword=params.keyword, attribute_id=attribute_id
    )
    total = qs.count()
    column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )

    ids = [a.pk for a in page]
    values = _values_by_attribute(ids, country_id, language_id)
    products = _linked_products(page, language_id)
    return [_record(a, values.get(a.pk, []), products.get(a.pk)) for a in page], total


def _values_by_attribute(attribute_ids: list[int], country_id: int, language_id: int) -> dict[int, list[dict]]:
    rows = (
        AttributeValue.objects.filter(attribute_id__in=attribute_ids, is_deleted=False)
        .filter(value_in_country(country_id))
        .annotate(
            attribute_value_name=Subquery(
                AttributeValueDescription.objects.filter(
                    attribute_value=OuterRef("pk"), language_id=language_id
                ).values("attribute_value_name")[:1]
            )
        )
        .filter(attribute_value_name__isnull=False)
        .order_by("id")
    )
    out: dict[int, list[dict]] = {}
    for v in rows:
        out.setdefault(v.attribute_id, []).append(
            {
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
                "image_url": inline_or_stored_image_url(v.image_name, v.dir_name, v.image_data, v.image_mime),
            }
        )
    return out


def _linked_products(attributes: list[Attribute], language_id: int) -> dict[int, dict]:
    """The product an attribute belongs to: its own product, else the first product that uses it."""
    ids = [a.pk for a in attributes]
    first_use = dict(
        ProductAttribute.objects.filter(attribute_id__in=ids)
        .filter(Q(is_deleted=False))
        .order_by("attribute_id", "id")
        .values_list("attribute_id", "product_id")
        .distinct("attribute_id")  # one row per attribute: the oldest use
    )
    linked = {a.pk: a.product_id or first_use.get(a.pk) for a in attributes}
    product_ids = {p for p in linked.values() if p}
    names = dict(
        ProductDescription.objects.filter(product_id__in=product_ids, language_id=language_id).values_list(
            "product_id", "product_name"
        )
    )
    skus = dict(Product.objects.filter(pk__in=product_ids).values_list("pk", "product_sku"))
    return {
        attr_id: {"id": pid, "product_name": names.get(pid), "product_sku": skus.get(pid)}
        for attr_id, pid in linked.items()
        if pid
    }


def _record(a: Attribute, values: list[dict], product: dict | None) -> dict:
    return {
        "id": a.pk,
        "type": a.type,
        "sort_order": a.sort_order,
        "country_id": a.country_id,
        "created_by": a.created_by,
        "is_deleted": int(a.is_deleted),
        "created_at": laravel_datetime(a.created_at),
        "updated_at": laravel_datetime(a.updated_at),
        "attribute_id": a.pk,
        "attribute_name": a.attribute_name,
        "attribute_values": values,
        "product_id": product["id"] if product else None,
        "product_name": product["product_name"] if product else None,
        "product_sku": product["product_sku"] if product else None,
        "product": product,
    }
