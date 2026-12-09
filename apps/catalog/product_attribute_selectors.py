"""The attributes a product form offers once a category is chosen (Laravel `CategoryController@GetAttributesByCategory`,
a 250 line method with a nested closure and three description joins per attribute and per value)."""

from django.db.models import Q

from apps.common.files import inline_or_stored_image_url

from .category_selectors import clean_image_name
from .models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Category,
    CategoryAttribute,
    ProductAttribute,
    ProductAttributeLink,
    ProductCategoryMapping,
)


def _live_links(**filters):
    return ProductAttribute.objects.filter(**filters).filter(Q(is_deleted=False)).exclude(attribute_value_id=0)


def _names(model, column: str, key: str, ids: set[int], language_id: int) -> dict[int, str]:
    """name by id: the wanted language, else any other."""
    out: dict[int, str] = {}
    rows = (
        model.objects.filter(**{f"{key}__in": ids}).order_by(key, "language_id").values_list(key, "language_id", column)
    )
    for item_id, lang, name in rows:
        if (name or "").strip() and (item_id not in out or lang == language_id):
            out[item_id] = name.strip()
    return out


def attributes_for_category(*, category_id: int, language_id: int, product_id: int | None = None) -> dict | None:
    """The category with its attributes and their values, or None when the category does not exist.

    With a product: the attributes the product already has plus the category's own (so one connected to the category
    later shows up too), each with every value it can take (the product's own and the shared ones) and the product's
    choices marked `selected`. Laravel showed only what the product already had, so an attribute added to the category
    afterwards could never be picked on an existing product. Without a product: the category's own attributes plus the
    ones already used by its products, and in `dropdown` every other attribute of the country.
    """
    category = Category.objects.filter(pk=category_id, is_deleted=False).first()
    if category is None:
        return None
    if product_id:
        assigned = {}
        for attribute_id, value_id in _live_links(product_id=product_id).values_list(
            "attribute_id", "attribute_value_id"
        ):
            assigned.setdefault(attribute_id, set()).add(value_id)
        own = CategoryAttribute.objects.filter(category=category).values_list("attribute_id", flat=True)
        # attributes put on the product from the attribute's page, whose values are still to be picked
        linked = ProductAttributeLink.objects.filter(product_id=product_id, attribute__is_deleted=False)
        attribute_ids = list(assigned)
        for attribute_id in [*linked.values_list("attribute_id", flat=True), *own]:
            if attribute_id not in attribute_ids:
                attribute_ids.append(attribute_id)
    else:
        assigned = {}
        own = CategoryAttribute.objects.filter(category=category).values_list("attribute_id", flat=True)
        used = _live_links(
            product_id__in=ProductCategoryMapping.objects.filter(category=category, is_deleted=False).values(
                "product_id"
            )
        ).values_list("attribute_id", flat=True)
        attribute_ids = sorted(set(own) | set(used))

    records = _build(attribute_ids, language_id, assigned, product_id=product_id)
    records = _unique_by_name(records)
    dropdown = []
    if not product_id:
        shown = {r["id"] for r in records}
        others = (
            Attribute.objects.filter(is_deleted=False, country_id=category.country_id)
            .filter(Q(product__isnull=True))
            .exclude(pk__in=shown)
            .order_by("id")
            .values_list("pk", flat=True)
        )
        dropdown = _build(list(others), language_id, {})

    return {
        "category": {"id": category.pk, "attribute_id": [r["id"] for r in records]},
        "records": records,
        "dropdown": dropdown,
    }


def _build(
    attribute_ids: list[int], language_id: int, assigned: dict[int, set[int]], *, product_id: int | None = None
) -> list[dict]:
    if not attribute_ids:
        return []
    attributes = {
        a.pk: a for a in Attribute.objects.filter(pk__in=attribute_ids, is_deleted=False).order_by("product_id", "id")
    }
    names = _names(AttributeDescription, "attribute_name", "attribute_id", set(attributes), language_id)
    values = AttributeValue.objects.filter(attribute_id__in=attributes, is_deleted=False).order_by("id")
    if product_id:  # a value made for another product is not offered here
        values = values.filter(Q(product__isnull=True) | Q(product_id=product_id))
    value_names = _names(
        AttributeValueDescription, "attribute_value_name", "attribute_value_id", {v.pk for v in values}, language_id
    )
    by_attribute: dict[int, list[AttributeValue]] = {}
    for v in values:
        wanted = None if product_id else assigned.get(v.attribute_id)
        if v.pk in value_names and (wanted is None or v.pk in wanted):
            by_attribute.setdefault(v.attribute_id, []).append(v)

    out = []
    for attribute_id in attribute_ids:
        a = attributes.get(attribute_id)
        if a is None or attribute_id not in names or attribute_id not in by_attribute:
            continue  # no name, or nothing to choose from
        chosen = assigned.get(attribute_id, set())
        items = [
            {
                "id": v.pk,
                "attribute_id": a.pk,
                "attribute_value_id": v.pk,
                "attribute_value_name": value_names[v.pk],
                "selected": v.pk in chosen,
                "image_url": inline_or_stored_image_url(
                    clean_image_name(v.image_name), v.dir_name, v.image_data, v.image_mime
                ),
            }
            for v in by_attribute[attribute_id]
        ]
        out.append(
            {
                "id": a.pk,
                "attribute_id": a.pk,
                "type": a.type,
                "attribute_name": names[attribute_id],
                "attribute_values": items,
                "selected": [i["id"] for i in items if i["selected"]],
            }
        )
    return out


def _unique_by_name(records: list[dict]) -> list[dict]:
    """A product's own attribute is not offered next to a general one of the same name (the general one wins).

    Two general attributes with one name (say two "Color" lists with different values) are different attributes and
    both stay: Laravel hid the second, so its values could never be picked.
    """
    own_ids = set(
        Attribute.objects.filter(pk__in=[r["id"] for r in records], product__isnull=False).values_list("pk", flat=True)
    )
    general_names = {r["attribute_name"].lower() for r in records if r["id"] not in own_ids}
    return [r for r in records if r["id"] not in own_ids or r["attribute_name"].lower() not in general_names]
