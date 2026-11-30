"""The product card the storefront draws everywhere (home rows, category page, search, "see more").

Laravel built it with ~15 copy-pasted queries per card and ran them again for every product (N+1: a home page of 24
cards cost hundreds of queries). Here a whole page of cards is enriched with one query per piece of data.
"""

from decimal import Decimal

from apps.accounts.models import User
from apps.common.html import clean_html
from apps.common.storefront import money, number_or_none
from apps.payments.models import Discount
from apps.promotions.storefront_selectors import NO_DISCOUNT, promo_discounts
from apps.shopping.storefront_selectors import added_list_ids
from apps.vendors.models import StoreAddress

from .models import ProductDescription, ProductGallery, Review

FIXED_DISCOUNT_NAMES = {"fix", "reparar"}  # English and Spanish spelling of the "fixed amount" type


def _rating(raw) -> float | None:
    number = number_or_none(raw)
    return float(number) if number is not None and 0 <= number <= 5 else None


def review_stats(product_ids: list[int], language_id: int) -> dict[int, tuple[float, int]]:
    """{product_id: (average rating, number of reviews)} for the reviews written in this language."""
    rows = Review.objects.filter(
        product_id__in=product_ids, language_id=language_id, is_deleted=False, parent__isnull=True
    ).values_list("product_id", "rating")  # replies are not reviews; an unreadable rating is not a 0-star vote
    sums: dict[int, list[float]] = {}
    for product_id, raw in rows:
        rating = _rating(raw)
        if rating is not None and rating >= 1:
            sums.setdefault(product_id, []).append(rating)
    return {pid: (sum(r) / len(r), len(r)) for pid, r in sums.items()}


def discounted_price(price, discount, kind: str | None) -> str:
    """The price after the product's own discount ("Fix" = amount off, anything else = percent). "" without one."""
    if kind is None:
        return ""
    base, off = number_or_none(price) or Decimal(0), Decimal(discount or 0)
    result = base - off if kind.lower() in FIXED_DISCOUNT_NAMES else base - base * off / 100
    return money(result)


def build_cards(descriptions: list[ProductDescription], *, language_id: int, shopper=None) -> list[dict]:
    """Cards for `descriptions` (ProductDescription rows with `.product` loaded), in the same order."""
    if not descriptions:
        return []
    products = [d.product for d in descriptions]
    ids = [p.pk for p in products]

    gallery: dict[int, list[dict]] = {}
    for item in ProductGallery.objects.filter(product_id__in=ids, is_deleted=False).order_by("id"):
        gallery.setdefault(item.product_id, []).append({"id": item.pk, "image_name": item.image_name})

    stats = review_stats(ids, language_id)
    sellers = dict(User.objects.filter(pk__in={p.created_by for p in products}).values_list("pk", "first_name"))
    store_names = dict(
        StoreAddress.objects.filter(store_id__in={p.store_id for p in products}, language_id=language_id)
        .order_by("-id")
        .values_list("store_id", "store_name")
    )
    kinds = dict(
        Discount.objects.filter(pk__in={d.discount_type for d in descriptions if d.discount_type}).values_list(
            "pk", "discount_type"
        )
    )
    promos = promo_discounts(products)
    lists = added_list_ids(shopper, ids)

    cards = []
    for d in descriptions:
        p = d.product
        promo = promos.get(p.pk, NO_DISCOUNT)
        average, count = stats.get(p.pk, (0, 0))
        promo_price = max(Decimal(0), (number_or_none(p.special_price) or Decimal(0)) - Decimal(str(promo.amount)))
        card = {
            "id": p.pk,
            "product_id": p.pk,
            "product_sku": p.product_sku,
            "brand": p.brand,
            "slug": d.slug,
            "store_id": p.store_id,
            "language_id": d.language_id,
            "product_name": d.product_name,
            "product_code": d.product_code,
            "product_keyword": d.product_keyword,
            "bar_code": d.bar_code,
            "discount_type": d.discount_type,
            "discount": d.discount,
            "featured_image_name": d.featured_image_name,
            "featured_dir_name": d.featured_dir_name,
            "description": clean_html(d.description),
            "quantity": p.quantity,
            "stock": "Out of stock" if not p.quantity else "In stock",
            "price": money(p.price),
            "special_price": money(p.special_price),
            "promocode_discount": promo.amount,
            "promocode_discount_type": promo.kind,
            "promocode_discount_value": promo.value,
            "promo_discounted_price": money(promo_price),
            "gallery": gallery.get(p.pk, []),
            "discount_price": discounted_price(p.price, d.discount, kinds.get(d.discount_type)),
            "sold_by": sellers.get(p.created_by),
            "store_name": store_names.get(p.store_id, ""),
            "avg_rating": average,
            "total_review": count,
        }
        if shopper is not None:
            card["added_shopping_list_ids"] = lists.get(p.pk)
        cards.append(card)
    return cards
