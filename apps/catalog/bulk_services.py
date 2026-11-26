"""Importing products from a file (Laravel `ProductController@ImportProduct`, 400 lines in one closure) and
attaching pictures to the imported products afterwards (`UpdateProductImages`)."""

import logging

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.locations.models import Country, Language
from apps.payments.models import Discount
from apps.vendors.models import Store

from .bulk_file import column_map, is_sample_row
from .bulk_parse import BulkRow, parse_row
from .models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Category,
    Product,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
)
from .product_scopes import products_visible_to, stores_visible_to
from .product_services import special_price
from .translation import Translator, get_translator, safe_translate

LANGUAGES = ("en", "es")
logger = logging.getLogger(__name__)


class BulkError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def _discount_type_id(language_id: int, fixed: bool) -> int | None:
    wanted = ("fix", "reparar") if fixed else ("percent", "por ciento")
    for pk, name in Discount.objects.filter(language_id=language_id, is_deleted=False).values_list(
        "pk", "discount_type"
    ):
        if (name or "").lower() in wanted:
            return pk
    return None


def _find_existing(row: BulkRow, store_id: int) -> Product | None:
    """The product this line is about: by SKU, else GTIN (or product code), else MPN, in the same store."""
    live = Product.objects.filter(is_deleted=False, store_id=store_id)
    if row.sku and (found := live.filter(product_sku=row.sku).first()):
        return found
    if row.gtin and (found := live.filter(gtin=row.gtin).first() or live.filter(product_code=row.gtin).first()):
        return found
    if row.mpn:
        return live.filter(mpn=row.mpn).first()
    return None


# ------------------------------------------------------------------------------- attributes of one product
def _attribute_for(name: str, product: Product, country_id: int, user, translator: Translator, languages) -> Attribute:
    """The product's own attribute of that name (bulk imported attributes belong to their product)."""
    found = (
        Attribute.objects.filter(product=product, is_deleted=False, attributedescription__attribute_name__iexact=name)
        .order_by("id")
        .first()
    )
    if found:
        return found
    attribute = Attribute.objects.create(type="Check Box", country_id=country_id, product=product, created_by=user.pk)
    for code, language in languages.items():
        AttributeDescription.objects.create(
            attribute=attribute, language=language, attribute_name=safe_translate(name, "en", code, translator)
        )
    return attribute


def _value_for(name: str, attribute: Attribute, product: Product, country_id: int, translator: Translator, languages):
    found = (
        AttributeValue.objects.filter(
            attribute=attribute, is_deleted=False, attributevaluedescription__attribute_value_name=name
        )
        .order_by("id")
        .first()
    )
    if found:
        return found
    value = AttributeValue.objects.create(attribute=attribute, country_id=country_id, product=product)
    for code, language in languages.items():
        AttributeValueDescription.objects.create(
            attribute=attribute,
            attribute_value=value,
            language=language,
            attribute_value_name=safe_translate(name, "en", code, translator),
        )
    return value


def _save_attributes(product, row: BulkRow, country_id, user, translator, languages) -> tuple[list[dict], list[dict]]:
    ProductAttribute.objects.filter(product=product).delete()
    now, used, combinations, attributes = timezone.now(), set(), [], []
    for attribute_name, value_name in row.attributes:
        attribute = _attribute_for(attribute_name, product, country_id, user, translator, languages)
        used.add(attribute.pk)
        if attribute.pk not in [a["attribute_id"] for a in attributes]:
            attributes.append({"name": attribute_name, "attribute_id": attribute.pk})
        value = _value_for(value_name, attribute, product, country_id, translator, languages)
        ProductAttribute.objects.get_or_create(
            product=product,
            attribute=attribute,
            attribute_value=value,
            defaults={"created_at": now, "updated_at": now},
        )
        combinations.append(
            {
                "attribute": attribute_name,
                "value": value_name,
                "attribute_id": attribute.pk,
                "attribute_value_id": value.pk,
            }
        )
    # attributes this product owned before the file, that the file no longer mentions
    Attribute.objects.filter(product=product, is_deleted=False).exclude(pk__in=used).update(is_deleted=True)
    return attributes, combinations


# ------------------------------------------------------------------------------------------ one product
def _save_product(row: BulkRow, *, user, store_id: int, country_id: int, translator, languages) -> dict:
    existing = _find_existing(row, store_id)
    now = timezone.now()
    english = languages["en"].pk if "en" in languages else None
    type_en = _discount_type_id(english, row.fixed_discount) if english else None
    fields = {
        "country_id": country_id,
        "store_id": store_id,
        "product_sku": row.sku or None,
        "brand": row.brand or None,
        "product_code_type": row.code_type or ("GTIN" if row.gtin else None),
        "gtin": row.gtin or None,
        "product_code": row.gtin or None,
        "mpn": row.mpn or None,
        "price": row.price,
        # Laravel copied the price here and ignored the discount
        "special_price": float(special_price(row.price, row.discount, type_en) or 0),
        "tax_on_product": row.tax,
        "quantity": row.quantity,  # the column called min_quantity feeds `quantity`, `quantity` feeds `total_quantity`
        "total_quantity": row.total_quantity,
        "is_deleted": False,
        "updated_at": now,
    }
    if existing:
        product = existing
        for column, value in fields.items():
            setattr(product, column, value)
        product.save()
    else:
        product = Product.objects.create(
            created_by=user.pk, sub_category_id="", product_variant="", status=True, created_at=now, **fields
        )
    keywords = ",".join(row.keywords)
    for code, language in languages.items():
        name = safe_translate(row.name, "en", code, translator) if row.name else f"Product {product.pk}"
        ProductDescription.objects.update_or_create(
            product=product,
            language=language,
            defaults={
                "product_name": name,
                "slug": f"{product.pk}-{slugify(name)}".lower(),
                "meta_title": safe_translate(row.meta_title, "en", code, translator) if row.meta_title else name,
                "meta_keywords": name,
                "meta_description": safe_translate(row.meta_description, "en", code, translator)
                if row.meta_description
                else name,
                "discount": row.discount,
                "discount_type": _discount_type_id(language.pk, row.fixed_discount),
                "product_keyword": keywords,
                "description": safe_translate(row.description, "en", code, translator) if row.description else "",
                "specification": safe_translate(row.specification, "en", code, translator) if row.specification else "",
                "updated_at": now,
            },
        )
    if row.category_ids:
        ProductCategoryMapping.objects.filter(product=product).delete()
        ProductCategoryMapping.objects.bulk_create(
            [
                ProductCategoryMapping(product=product, category_id=c, created_at=now, updated_at=now)
                for c in row.category_ids
            ]
        )
    attributes, combinations = _save_attributes(product, row, country_id, user, translator, languages)
    images = _existing_images(product)
    return {
        "id": product.pk,
        "product_sku": row.sku,
        "gtin": row.gtin,
        "mpn": row.mpn,
        "name": row.name,
        "action": "updated" if existing else "created",
        "attributes": attributes,
        "attribute_combinations": combinations,
        **images,
    }


def _existing_images(product: Product) -> dict:
    description = (
        ProductDescription.objects.filter(product=product)
        .exclude(featured_image_name__isnull=True)
        .exclude(featured_image_name="")
        .order_by("language_id")
        .first()
    )
    gallery = list(
        ProductGallery.objects.filter(product=product, is_deleted=False).values("id", "image_name", "dir_name")
    )
    has = bool(description) or bool(gallery)
    return {
        "featured_image_name": description.featured_image_name if description else None,
        "featured_dir_name": description.featured_dir_name if description else None,
        "gallery": gallery,
        "images_preserved": has,
        "images_required": not has,
    }


# ----------------------------------------------------------------------------------------------- import
def import_products(*, user, store_id: int, header_country_id: int, rows: list[list[str]], translator=None) -> dict:
    """Creates or updates a product for every line of the file. A bad line is reported and skipped; the others are
    saved (each line is its own transaction)."""
    store = Store.objects.filter(pk=store_id, is_deleted=False).first()
    if store is None:
        raise BulkError("The selected store was not found.")
    if not stores_visible_to(user).filter(pk=store_id).exists():
        raise BulkError("You cannot add products to this store.")
    if not rows:
        raise BulkError("The file is empty.")
    translator = translator or get_translator()
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    columns = column_map(rows[0])
    if "product_name" not in columns or "product_sku" not in columns:
        raise BulkError("The file does not look like the template. Download the sample file and use it.")

    countries = set(Country.objects.values_list("pk", flat=True))
    live_categories = set(Category.objects.filter(is_deleted=False).values_list("pk", flat=True))
    imported, errors, duplicates, seen = [], [], [], {}
    for index, raw in enumerate(rows[1:], start=2):  # row 1 is the header, so the first line of products is row 2
        cells = {name: (raw[i].strip() if i < len(raw) else "") for name, i in columns.items()}
        if is_sample_row(cells):
            continue
        row = parse_row(cells, index)
        if row is None:
            continue
        if isinstance(row, str):
            errors.append(row)
            continue
        country_id = row.country_id or header_country_id
        problem = (
            f"Row {index}: country {country_id} does not exist"
            if country_id not in countries
            else next(
                (f"Row {index}: category {c} does not exist" for c in row.category_ids if c not in live_categories),
                None,
            )
        )
        if problem:
            errors.append(problem)
            continue
        if row.sku:
            if row.sku in seen:
                duplicates.append(
                    f"Row {index}: Duplicate SKU '{row.sku}' found (first occurrence at row {seen[row.sku]})"
                )
                continue
            seen[row.sku] = index
        try:
            with transaction.atomic():
                imported.append(
                    _save_product(
                        row,
                        user=user,
                        store_id=store_id,
                        country_id=country_id,
                        translator=translator,
                        languages=languages,
                    )
                )
        except Exception:  # one bad line must not stop the file; the reason stays in the log, not in the answer
            logger.exception("Bulk import: row %s failed", index)
            errors.append(f"Row {index}: the product could not be saved.")
    return {"imported": imported, "errors": errors, "duplicates": duplicates}


# ------------------------------------------------------------------------------------------------ images
@transaction.atomic
def update_images(*, user, products: list[dict]) -> dict:
    """Gives imported products their pictures. Per product: `images` (the first is the featured one) replaces the
    gallery; `attribute_images` gives pictures to attribute values the product uses. Nothing sent means the
    product's existing pictures are kept."""
    updated, failed, now = [], [], timezone.now()
    for item in products:
        product = (
            Product.objects.filter(pk=item.get("id"), is_deleted=False).filter(products_visible_to(user)).first()
            if str(item.get("id") or "").isdigit()
            else None
        )
        if product is None:
            failed.append({"id": item.get("id"), "error": "Product not found"})
            continue
        images = [
            {"name": str(i.get("image_name") or "").strip(), "dir": str(i.get("dir_name") or "").strip()}
            for i in item.get("images") or []
            if isinstance(i, dict) and str(i.get("image_name") or "").strip()
        ]
        if images:
            first = images[0]
            ProductDescription.objects.filter(product=product).update(
                featured_image_name=first["name"], featured_dir_name=first["dir"], updated_at=now
            )
            ProductGallery.objects.filter(product=product).delete()
            ProductGallery.objects.bulk_create(
                [
                    ProductGallery(
                        product=product, image_name=i["name"], dir_name=i["dir"], created_at=now, updated_at=now
                    )
                    for i in images
                ]
            )
        own_values = set(ProductAttribute.objects.filter(product=product).values_list("attribute_value_id", flat=True))
        valued = 0
        for entry in item.get("attribute_images") or []:
            value_id = (
                int(entry["attribute_value_id"])
                if isinstance(entry, dict) and str(entry.get("attribute_value_id") or "").isdigit()
                else None
            )
            name = str((entry or {}).get("image_name") or "").strip() if isinstance(entry, dict) else ""
            if value_id in own_values and name:
                AttributeValue.objects.filter(pk=value_id).update(
                    image_name=name, dir_name=str(entry.get("dir_name") or ""), image_data=None, image_mime=None
                )
                valued += 1
        updated.append(
            {
                "id": product.pk,
                "status": "updated" if images or valued else "preserved",
                "gallery_images_count": len(images),
                "attribute_images_saved": valued,
            }
        )
    return {"updated": updated, "failed": failed}
