"""Reads of the shopper's own product review page (storefront Phase 5)."""

from apps.common.api import laravel_datetime
from apps.common.php_serialize import read_php_value, read_string_list
from apps.orders.models import OrderItem

from .models import (
    CategoryDescription,
    Product,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
    Review,
)

# Items in these states were handed to the shopper: only then may they review the product.
REVIEWABLE_STATUSES = ("delivered", "completed", "picked up")


def _list(raw) -> list:
    value = read_php_value(raw, default=[])
    return value if isinstance(value, list) else []


def product_ids_of(product_id: int) -> list[int]:
    """The product and its variants: a shopper who bought a variant has bought the product."""
    variants = Product.objects.filter(product_variant=str(product_id)).values_list("pk", flat=True)
    return [product_id, *variants]


def bought_item(user, product_id: int) -> OrderItem | None:
    """The shopper's latest delivered line of the product (or of one of its variants), or None."""
    return (
        OrderItem.objects.select_related("order")
        .filter(
            product_id__in=product_ids_of(product_id),
            order__user=user,
            status__in=REVIEWABLE_STATUSES,
        )
        .order_by("-id")
        .first()
    )


def own_review(user, review_id: int) -> Review | None:
    return Review.objects.filter(pk=review_id, user=user, is_deleted=False).first()


def existing_review(user, product_id: int, language_id: int) -> Review | None:
    return (
        Review.objects.filter(user=user, product_id=product_id, language_id=language_id, is_deleted=False)
        .order_by("-id")
        .first()
    )


def category_features(product_id: int, language_id: int) -> list[dict]:
    """The features of the product's category a shopper rates one by one, each starting at 0."""
    mapping = ProductCategoryMapping.objects.filter(product_id=product_id, is_deleted=False).order_by("id").first()
    if mapping is None:
        return []
    description = CategoryDescription.objects.filter(category_id=mapping.category_id, language_id=language_id).first()
    return [{"name": name, "rating": 0} for name in read_string_list(description.features if description else None)]


def _gallery(product_id: int) -> list[dict]:
    return [
        {"id": g.pk, "product_id": g.product_id, "dir_name": g.dir_name, "image_name": g.image_name}
        for g in ProductGallery.objects.filter(product_id=product_id, is_deleted=False).order_by("id")
    ]


def order_detail(item: OrderItem, language_id: int) -> dict:
    """The purchase the review is about: what was bought, when, from which shop, in the shopper's language."""
    from apps.orders import customer_parts
    from apps.vendors.models import StoreAddress

    product = Product.objects.filter(pk=item.product_id).first()
    name = ProductDescription.objects.filter(product_id=item.product_id, language_id=language_id).first()
    shop = StoreAddress.objects.filter(store_id=product.store_id, language_id=language_id).first() if product else None
    return {
        "currency": item.currency,
        "price": f"{item.price:.2f}",
        "quantity": item.quantity,
        "status": item.status,
        "orderDate": laravel_datetime(item.created_at),
        "deliveredDate": laravel_datetime(item.deliveredDate),
        "custom_order_id": item.order.custom_order_id,
        "product_id": item.product_id,
        "order_storage": customer_parts.storage_of(item.order_storage),
        "gallery": _gallery(item.product_id),
        "product_name": name.product_name if name else None,
        "store_name": shop.store_name if shop else None,
    }


def my_reviews(user, product_id: int, language_id: int, *, per_page: int, offset: int) -> tuple[list[dict], int]:
    rows = Review.objects.filter(user=user, product_id=product_id, language_id=language_id, is_deleted=False)
    total = rows.count()
    out = []
    for r in rows.order_by("-id")[offset : offset + per_page]:
        out.append(
            {
                "id": r.pk,
                "user_id": r.user_id,
                "product_id": r.product_id,
                "title": r.title,
                "description": r.review,
                "rating": r.rating,
                "created_at": laravel_datetime(r.created_at),
                "first_name": user.first_name,
                "last_name": user.last_name,
                "image": _list(r.image),
                "video": _list(r.video),
                "username": r.username,
                "feature_rating": _list(r.feature_rating),
            }
        )
    return out, total
