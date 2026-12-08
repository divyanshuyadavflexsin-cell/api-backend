"""Changing products (Laravel NewProductController, HomeController@AddProduct ...). Business rules live here."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.locations.models import Language
from apps.payments.models import Discount
from apps.vendors.models import Store

from .models import (
    AttributeValue,
    Category,
    CategoryAttribute,
    Product,
    ProductAttribute,
    ProductAttributeLink,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
    ProductVariantAttribute,
)
from .product_scopes import products_visible_to, stores_visible_to
from .translation import Translator, get_translator, safe_translate

LANGUAGES = ("en", "es")


def delete_product(user, product_id: int) -> bool:
    """Soft delete (the row stays, flagged). Only a product the user may see can be deleted: Laravel let any
    signed-in user delete any product by its id. Laravel also removed it from the Algolia search index here; that
    belongs to the search work (the keys it used are in the old repository and must be replaced)."""
    return bool(
        Product.objects.filter(pk=product_id, is_deleted=False)
        .filter(products_visible_to(user))
        .update(is_deleted=True, updated_at=timezone.now())
    )


# ------------------------------------------------------------------------------------ create and update
PERCENT_NAMES = {"percent", "por ciento"}  # the discount types are rows in `discounts`, in English and Spanish


class ProductError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def special_price(price: Decimal | None, discount: int | None, discount_type: int | None) -> Decimal:
    """The price after the discount. Laravel compared the type with the word 'percent' (it is an id), so a
    percentage discount was always taken off as a fixed amount, and on update the discount was ignored."""
    if price is None or not discount or not discount_type:
        return price
    kind = (Discount.objects.filter(pk=discount_type).values_list("discount_type", flat=True).first() or "").lower()
    reduced = price * (Decimal(100) - Decimal(min(discount, 100))) / 100 if kind in PERCENT_NAMES else price - discount
    return max(reduced, Decimal(0)).quantize(Decimal("0.01"))


def _check_store_and_category(user, data: dict, country_id: int) -> None:
    if not Store.objects.filter(pk=data["store_id"], is_deleted=False).exists():
        raise ProductError("The selected store was not found.")
    if not stores_visible_to(user).filter(pk=data["store_id"]).exists():
        raise ProductError("You cannot add products to this store.")
    if data["category_id"] and not Category.objects.filter(pk=data["category_id"], is_deleted=False).exists():
        raise ProductError("The selected category was not found.")
    valid = set(
        AttributeValue.objects.filter(pk__in=[v for _, v in data["attributes"]], is_deleted=False).values_list(
            "pk", "attribute_id"
        )
    )
    for attribute_id, value_id in data["attributes"]:
        if (value_id, attribute_id) not in valid:
            raise ProductError("One of the selected attribute values does not exist.")


def _write_descriptions(product: Product, data: dict, translator: Translator) -> None:
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=LANGUAGES)}
    source, now = data["from_language"], timezone.now()
    keywords = ",".join(data["keywords"])
    for code in LANGUAGES:
        if code not in languages:
            continue

        def tr(text: str, code=code) -> str:
            return safe_translate(text, source, code, translator) if text else text

        name = tr(data["product_name"])
        ProductDescription.objects.update_or_create(
            product=product,
            language=languages[code],
            defaults={
                "product_name": name,
                "slug": f"{product.pk}-{slugify(name)}",
                "meta_title": tr(data["meta_title"]) or name,
                "meta_description": tr(data["meta_description"]) or name,
                "meta_keywords": keywords,
                "product_keyword": keywords,
                "featured_image_name": data["featured_image_name"],
                "featured_dir_name": data["featured_dir_name"],
                "discount": data["discount"],
                "discount_type": data["discount_type"],
                "description": tr(data["product_description"]),
                "specification": tr(data["specification"]),
                "created_at": now,
                "updated_at": now,
            },
        )


def _write_gallery_category_attributes(product: Product, data: dict, *, draft: bool = False) -> None:
    """Replaces the category, pictures and attributes. A draft only replaces what has been filled in so far."""
    now = timezone.now()
    if data["category_id"] or not draft:
        ProductCategoryMapping.objects.filter(product=product).delete()
        ProductCategoryMapping.objects.create(
            product=product, category_id=data["category_id"], created_at=now, updated_at=now
        )
    if data["images"] or not draft:
        ProductGallery.objects.filter(product=product).delete()
        ProductGallery.objects.bulk_create(
            [
                ProductGallery(
                    product=product,
                    image_name=image["name"],
                    dir_name=image["dir"] or data["featured_dir_name"],
                    created_at=now,
                    updated_at=now,
                )
                for image in data["images"]
            ]
        )
    if data["attributes"] or not draft:
        ProductAttribute.objects.filter(product=product).delete()
        ProductAttribute.objects.bulk_create(
            [
                ProductAttribute(product=product, attribute_id=a, attribute_value_id=v, created_at=now, updated_at=now)
                for a, v in data["attributes"]
            ]
        )


def _special(data: dict) -> float | None:
    result = special_price(data["price"], data["discount"], data["discount_type"])
    return None if result is None else float(result)


def _product_fields(data: dict) -> dict:
    return {
        "store_id": data["store_id"],
        "product_sku": data["product_sku"],
        "gtin": data["gtin"] or None,
        "price": data["price"],
        "special_price": _special(data),
        "brand": data["brand"] or None,
        "product_code_type": data["product_code_type"] or None,
        "product_code": data["product_code"] or None,
        "mpn": data["mpn"] or None,
        "tax_on_product": data["tax_on_product"],
        "quantity": data["quantity"],
    }


@transaction.atomic
def create_product(*, user, country_id: int, data: dict, translator: Translator | None = None) -> Product:
    _check_store_and_category(user, data, country_id)
    now = timezone.now()
    product = Product.objects.create(
        country_id=country_id,
        created_by=user.pk,
        sub_category_id="",
        product_variant="",
        total_quantity=data["total_quantity"],
        created_at=now,
        updated_at=now,
        **_product_fields(data),
    )
    _write_descriptions(product, data, translator or get_translator())
    _write_gallery_category_attributes(product, data)
    return product


@transaction.atomic
def update_product(*, user, product_id: int, data: dict, translator: Translator | None = None) -> Product | None:
    """Edits a product the user may see and publishes it (a draft becomes active once the full form is submitted).
    Unlike Laravel it keeps the product's country (Laravel set it to the admin's) and runs in one transaction."""
    product = Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(user)).first()
    if product is None:
        return None
    _check_store_and_category(user, data, product.country_id)
    fields = _product_fields(data)
    if data["total_quantity"] is not None:
        fields["total_quantity"] = data["total_quantity"]
    for column, value in fields.items():
        setattr(product, column, value)
    product.status, product.updated_at = True, timezone.now()
    product.save()
    _write_descriptions(product, data, translator or get_translator())
    _write_gallery_category_attributes(product, data)
    return product


@transaction.atomic
def save_draft(
    *, user, country_id: int, data: dict, product_id: int | None = None, translator: Translator | None = None
) -> Product:
    """ "Save for later": creates (or, with `product_id`, updates) an inactive product from a half filled form."""
    _check_store_and_category(user, data, country_id)
    fields = _product_fields(data)
    now = timezone.now()
    if product_id:
        product = Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(user)).first()
        if product is None:
            raise ProductError("Product not found.")
        for column, value in fields.items():
            setattr(product, column, value)
        product.total_quantity = (
            data["total_quantity"] if data["total_quantity"] is not None else product.total_quantity
        )
        product.updated_at = now
        product.save()
    else:
        product = Product.objects.create(
            country_id=country_id,
            created_by=user.pk,
            sub_category_id="",
            product_variant="",
            total_quantity=data["total_quantity"],
            status=False,
            created_at=now,
            updated_at=now,
            **fields,
        )
    _write_descriptions(product, data, translator or get_translator())
    _write_gallery_category_attributes(product, data, draft=True)
    return product


@transaction.atomic
def unlink_attribute(user, *, attribute_id: int, product_id: int | None, category_id: int | None) -> None:
    """Removes an attribute (with all its values) from a product and/or from a category's attribute list."""
    if product_id:
        product = Product.objects.filter(pk=product_id, is_deleted=False).filter(products_visible_to(user)).first()
        if product is None:
            raise ProductError("Product not found.")
        ProductAttribute.objects.filter(product=product, attribute_id=attribute_id).delete()
        ProductAttributeLink.objects.filter(product=product, attribute_id=attribute_id).delete()
        ProductVariantAttribute.objects.filter(product=product, attribute_id=attribute_id).update(is_deleted=1)
        AttributeValue.objects.filter(attribute_id=attribute_id, product=product).update(product=None)
    if category_id:
        CategoryAttribute.objects.filter(category_id=category_id, attribute_id=attribute_id).delete()
