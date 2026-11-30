"""The product page: `GET get_product_details/{slug}`."""

from apps.accounts.models import User
from apps.common.api import laravel_datetime
from apps.common.html import clean_html
from apps.common.php_serialize import read_php_value
from apps.common.storefront import money, number_or_none
from apps.promotions.storefront_selectors import NO_DISCOUNT, promo_discounts
from apps.vendors.models import SellerFeedback, StoreAddress, StoreTiming

from . import storefront_selectors as sel
from .models import (
    AttributeDescription,
    AttributeValueDescription,
    Category,
    CategoryAttribute,
    CategoryDescription,
    Product,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
    Review,
)
from .storefront_cards import build_cards

ALSO_BOUGHT = 4
MAX_REVIEWS_SHOWN = 100
MAX_FEEDBACK_SHOWN = 50


def _list(raw) -> list:
    value = read_php_value(raw, default=[])
    return value if isinstance(value, list) else []


def _reviews(product_id: int, language_id: int) -> dict:
    """Customer reviews of the product with the rating breakdown the page draws."""
    mine = Review.objects.filter(product_id=product_id, language_id=language_id, is_deleted=False, parent__isnull=True)
    everyone = list(mine.values_list("rating", flat=True))  # cheap: one short text per review
    rows = list(mine.select_related("user").order_by("-id")[:MAX_REVIEWS_SHOWN])  # the page shows the newest only
    counts = {star: 0 for star in range(1, 6)}
    ratings = []
    for raw in everyone:  # the totals and the breakdown count EVERY review, not only the ones listed
        rating = number_or_none(raw)
        if rating is not None and 1 <= rating <= 5:
            counts[int(rating)] += 1
            ratings.append(int(rating))
    feature_sum: dict[str, float] = {}
    feature_n = 0
    records = []
    for r in rows:
        features = [f for f in _list(r.feature_rating) if isinstance(f, dict)]
        for f in features:
            name, score = str(f.get("name", "")), number_or_none(f.get("rating"))
            if name and score is not None:
                feature_sum[name] = feature_sum.get(name, 0) + float(score)
        if features:
            feature_n += 1
        records.append(
            {
                "user_id": r.user_id,
                "image": _list(r.image),
                "video": _list(r.video),
                "feature_rating": features,
                "title": r.title,
                "review": r.review,
                "rating": r.rating,
                "first_name": r.user.first_name,
                "dir_name": r.user.dir_name,
                "image_name": r.user.image_name,
                "created_at": laravel_datetime(r.created_at),
                "username": r.username,
            }
        )
    total = len(everyone)
    return {
        "user_reviews": records,
        "total_reviews": total,
        "avg_rating": round(sum(ratings) / len(ratings)) if ratings else 0,
        "all_average_rating": {
            f"{star} star": (round(counts[star] * 100 / total) if total else 0) for star in range(5, 0, -1)
        },
        "feature_reviews": {name: round(score / feature_n) for name, score in feature_sum.items()} if feature_n else {},
    }


def _level_wise(category: Category | None, language_id: int) -> list[dict]:
    """The category and its parents, top level first (the breadcrumb)."""
    chain: list[Category] = []
    node, guard = category, 0
    while node is not None and guard < 10:
        chain.append(node)
        node = Category.objects.filter(pk=node.parent_id, is_deleted=False).first() if node.parent_id else None
        guard += 1
    rows = sel.category_rows([c.pk for c in chain], language_id)
    return [
        {
            "id": c.pk,
            "parent_id": c.parent_id or 0,
            "category_name": rows[c.pk].category_name if c.pk in rows else None,
            "slug": rows[c.pk].slug if c.pk in rows else None,
        }
        for c in reversed(chain)
    ]


def _category_blocks(category: Category | None, language_id: int) -> tuple[list[dict], list[dict]]:
    if category is None:
        return [], []
    desc: CategoryDescription | None = sel.category_rows([category.pk], language_id).get(category.pk)
    attributes = list(
        CategoryAttribute.objects.filter(category_id=category.pk)
        .order_by("attribute_id")
        .values_list("attribute_id", flat=True)
    )
    detail = [
        {
            "id": category.pk,
            "keyword": category.keyword,
            "parent_id": category.parent_id or 0,
            "country_id": category.country_id,
            "status": category.status,
            "category_id": category.pk,
            "language_id": language_id,
            "category_name": desc.category_name if desc else None,
            "slug": desc.slug if desc else None,
            "description": clean_html(desc.description) if desc else None,
            "image_name": desc.image_name if desc else None,
            "dir_name": desc.dir_name if desc else None,
            "attribute_id": attributes,
        }
    ]
    related = list(Category.objects.filter(is_deleted=False, status=True).filter(parent_id=category.pk).order_by("id"))
    rows = sel.category_rows([category.pk, *[c.pk for c in related]], language_id)
    members = sorted([category, *related], key=lambda c: c.pk)
    category_map = [
        {"category_name": rows[c.pk].category_name, "slug": rows[c.pk].slug, "id": c.pk}
        for c in members
        if c.pk in rows
    ]
    return detail, category_map


def _attributes(product_id: int, language_id: int) -> list[dict]:
    pairs = list(ProductAttribute.objects.filter(product_id=product_id, is_deleted=False).order_by("id"))
    names = dict(
        AttributeDescription.objects.filter(
            attribute_id__in={p.attribute_id for p in pairs}, language_id=language_id
        ).values_list("attribute_id", "attribute_name")
    )
    values = {
        (v.attribute_id, v.attribute_value_id): v
        for v in AttributeValueDescription.objects.filter(
            attribute_value_id__in={p.attribute_value_id for p in pairs},
            language_id=language_id,
            attribute_value__is_deleted=False,
        ).select_related("attribute_value")
    }
    out = []
    for p in pairs:
        v = values.get((p.attribute_id, p.attribute_value_id))
        if v is None:
            continue
        out.append(
            {
                "id": p.attribute_value_id,
                "attribute_id": p.attribute_id,
                "attribute_value_id": p.attribute_value_id,
                "attribute_value_name": v.attribute_value_name,
                "attribute_name": names.get(p.attribute_id),
                "image_name": v.attribute_value.image_name,
                "dir_name": v.attribute_value.dir_name,
                "country_id": v.attribute_value.country_id,
            }
        )
    return out


def product_detail(*, slug: str, language_id: int, shopper) -> dict | None:
    """The product page record, or None when there is no such product on sale.

    The slug is looked up in any language (a Spanish link opens the English page too), then the page is built in the
    shopper's language. The product and its store must be active: a draft or disabled product answers "not found".
    """
    named = list(
        ProductDescription.objects.filter(slug=slug, is_deleted=False)
        .order_by("product_id")
        .values_list("product_id", flat=True)
        .distinct()[:5]
    )  # a slug used by a draft AND a live product must not hide the live one
    if not named:
        return None
    description = (
        ProductDescription.objects.filter(
            product_id__in=named,
            language_id=language_id,
            is_deleted=False,
            product__is_deleted=False,
            product__status=True,
            product__store__is_deleted=False,
            product__store__status=True,
        )
        .select_related("product")
        .order_by("product_id")
        .first()
    )
    if description is None:
        return None
    p: Product = description.product
    promo = promo_discounts([p]).get(p.pk, NO_DISCOUNT)
    mapping = ProductCategoryMapping.objects.filter(product_id=p.pk, is_deleted=False).order_by("id").first()
    category = (
        Category.objects.filter(pk=mapping.category_id, is_deleted=False, status=True).first() if mapping else None
    )
    category_detail, category_map = _category_blocks(category, language_id)
    store = StoreAddress.objects.filter(store_id=p.store_id, language_id=language_id).order_by("-id")
    store_name = store.values_list("store_name", flat=True).first()
    seller = User.objects.filter(pk=p.created_by).values_list("first_name", flat=True).first()
    promo_price = max(0.0, float(p.special_price or 0) - float(promo.amount))

    also_bought_rows = list(
        sel.ordered(
            sel.visible(country_id=p.country_id or 1, language_id=language_id, store_ids=[p.store_id]).exclude(
                product_id=p.pk
            ),
            "price_desc",
        )[:ALSO_BOUGHT]
    )
    record = {
        "id": p.pk,
        "store_id": p.store_id,
        "country_id": p.country_id,
        "sub_category_id": p.sub_category_id,
        "product_variant": p.product_variant,
        "product_sku": p.product_sku,
        "gtin": p.gtin,
        "price": money(p.price),
        "special_price": p.special_price,
        "quantity": p.quantity,
        "total_quantity": p.total_quantity,
        "viewed": p.viewed,
        "brand": p.brand,
        "product_code_type": p.product_code_type,
        "mpn": p.mpn,
        "tax_on_product": p.tax_on_product,
        "status": "1" if p.status else "0",  # the old API sent the text "1" / "0"
        "created_at": laravel_datetime(p.created_at),
        "updated_at": laravel_datetime(p.updated_at),
        "product_id": p.pk,
        "language_id": description.language_id,
        "slug": description.slug,
        "product_name": description.product_name,
        "product_code": description.product_code,
        "product_keyword": [k for k in (description.product_keyword or "").split(",")],
        "discount_type": description.discount_type,
        "featured_image_name": description.featured_image_name,
        "featured_dir_name": description.featured_dir_name,
        "bar_code": description.bar_code,
        "discount": description.discount,
        "description": clean_html(description.description),
        "specification": clean_html(description.specification),
        "category_id": category.pk if category else None,
        "meta_title": description.meta_title,
        "meta_keywords": description.meta_keywords,
        "meta_description": description.meta_description,
        "store_name": store_name,
        "category": category_detail,
        "sub_categories": _level_wise(category, language_id),
        "category_map": category_map,
        "promocode_discount": promo.amount,
        "promocode_discount_type": promo.kind,
        "promocode_discount_value": promo.value,
        "promo_discounted_price": money(promo_price),
        "gallery": [
            {"id": g.pk, "product_id": g.product_id, "dir_name": g.dir_name, "image_name": g.image_name}
            for g in ProductGallery.objects.filter(product_id=p.pk, is_deleted=False).order_by("id")
        ],
        "attr": _attributes(p.pk, language_id),
        "sold_by": seller,
        "store_address": [{"address_1": a, "address_2": b} for a, b in store.values_list("address_1", "address_2")],
        "open_hours": [
            {
                "day": t.day,
                "status": t.status,
                "from": t.opening_time.strftime("%H:%M:%S") if t.opening_time else None,
                "to": t.closing_time.strftime("%H:%M:%S") if t.closing_time else None,
            }
            for t in StoreTiming.objects.filter(
                store_id=p.store_id, language_id=language_id, is_deleted=False
            ).order_by("id")
        ],
        **_reviews(p.pk, language_id),
        "seller_feedback": [
            {
                "id": f.pk,
                "headline": f.headline,
                "review": f.review,
                "username": f.username,
                "created_at": laravel_datetime(f.created_at),
            }
            for f in SellerFeedback.objects.filter(product_id=p.pk, language_id=language_id).order_by("-id")[
                :MAX_FEEDBACK_SHOWN
            ]
        ],
        "customer_also_bought": build_cards(also_bought_rows, language_id=language_id, shopper=shopper),
    }
    if shopper is not None:
        from apps.shopping.storefront_selectors import added_list_ids

        record["added_shopping_list_ids"] = added_list_ids(shopper, [p.pk]).get(p.pk)
    return record
