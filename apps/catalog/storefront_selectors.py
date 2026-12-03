"""Reads behind the public storefront catalogue: home rows, category page, "see more", search.

Every product list starts from `visible()`: a product is for sale only when the product AND its store are active and
not deleted. Laravel checked only `is_deleted`, so products of a disabled or unapproved vendor stayed on the site, and
the single-product and search endpoints even showed unpublished drafts to anyone who knew the slug.
"""

from dataclasses import dataclass

from django.db.models import Avg, Case, Count, Exists, F, IntegerField, OuterRef, Q, QuerySet, Value, When

from apps.common.storefront import number_or_none
from apps.orders.models import OrderItem
from apps.vendors.models import StoreAddress
from apps.vendors.storefront_selectors import NearbyStore

from .models import (
    AttributeDescription,
    AttributeValueDescription,
    Category,
    CategoryDescription,
    ProductAttribute,
    ProductCategoryMapping,
    ProductDescription,
    Review,
)
from .storefront_cards import build_cards

HOME_ROW_SIZE = 4
CATEGORY_ROW_SIZE = 12  # Laravel returned EVERY product of the category in the "top sellers" row: capped
MAX_SEARCH_RESULTS = 50

ORDERS = {
    "latest": (F("product__created_at").desc(nulls_last=True), "-product_id"),
    "viewed": ("-product__viewed", "-product_id"),
}


# ---- the base queryset ------------------------------------------------------------------------------------------


def visible(*, country_id: int, language_id: int, store_ids: list[int] | None = None) -> QuerySet:
    """Descriptions (in this language) of products that can be bought today, optionally inside some stores."""
    qs = ProductDescription.objects.filter(
        language_id=language_id,
        is_deleted=False,
        product__is_deleted=False,
        product__status=True,
        product__country_id=country_id,
        product__store__is_deleted=False,
        product__store__status=True,
    ).select_related("product")
    if store_ids is not None:
        qs = qs.filter(product__store_id__in=store_ids)
    return qs


def ordered(qs: QuerySet, order: str) -> QuerySet:
    if order == "price_asc":
        return qs.order_by(F("product__price").asc(nulls_last=True), "product_id")
    if order == "price_desc":
        return qs.order_by(F("product__price").desc(nulls_last=True), "-product_id")
    return qs.order_by(*ORDERS.get(order, ORDERS["latest"]))


@dataclass(frozen=True)
class Filters:
    min_price: object = None
    max_price: object = None
    min_discount: object = None
    max_discount: object = None
    store_ids: tuple[int, ...] = ()
    category_ids: tuple[int, ...] = ()
    attribute_ids: tuple[int, ...] = ()
    value_ids: tuple[int, ...] = ()


def filtered(qs: QuerySet, f: Filters) -> QuerySet:
    low, high = number_or_none(f.min_price), number_or_none(f.max_price)
    if low is not None:
        qs = qs.filter(product__price__gte=low)
    if high is not None:
        qs = qs.filter(product__price__lte=high)
    low_d, high_d = number_or_none(f.min_discount), number_or_none(f.max_discount)
    if low_d is not None:
        qs = qs.filter(discount__gte=low_d)
    if high_d is not None:
        qs = qs.filter(discount__lte=high_d)
    if f.store_ids:
        qs = qs.filter(product__store_id__in=f.store_ids)
    if f.category_ids:
        qs = qs.filter(
            Exists(
                ProductCategoryMapping.objects.filter(
                    product_id=OuterRef("product_id"), category_id__in=f.category_ids, is_deleted=False
                )
            )
        )
    if f.attribute_ids:
        qs = qs.filter(
            Exists(
                ProductAttribute.objects.filter(
                    product_id=OuterRef("product_id"), attribute_id__in=f.attribute_ids, is_deleted=False
                )
            )
        )
    if f.value_ids:
        qs = qs.filter(
            Exists(
                ProductAttribute.objects.filter(
                    product_id=OuterRef("product_id"), attribute_value_id__in=f.value_ids, is_deleted=False
                )
            )
        )
    return qs


def page_of(qs: QuerySet, *, offset: int, limit: int) -> tuple[list[ProductDescription], int]:
    total = qs.count()
    return list(qs[offset : offset + limit]), total


def by_ids(qs: QuerySet, ids: list[int]) -> list[ProductDescription]:
    """The rows of `qs` for these product ids, in the order of `ids` (one row per product)."""
    found = {d.product_id: d for d in qs.filter(product_id__in=ids)}
    return [found[i] for i in ids if i in found]


# ---- categories -------------------------------------------------------------------------------------------------


def category_by_slug(slug: str) -> Category | None:
    """The active category with this slug. Slugs are stored per language, so any language's slug finds it."""
    if not slug:
        return None
    row = (
        CategoryDescription.objects.filter(
            slug=slug, is_deleted=False, category__is_deleted=False, category__status=True
        )
        .select_related("category")
        .order_by("id")
        .first()
    )
    return row.category if row else None


def children_of(category_ids: list[int]) -> list[Category]:
    return list(Category.objects.filter(parent_id__in=category_ids, is_deleted=False, status=True).order_by("id"))


def scope_ids(category: Category) -> list[int]:
    """The category and its direct children: what "products of this category" means (as Laravel)."""
    return [category.pk, *[c.pk for c in children_of([category.pk])]]


def descendant_ids(category_id: int, depth: int = 3) -> list[int]:
    """The category and the categories below it, `depth` levels (search may be narrowed to a whole department)."""
    seen, level = [category_id], [category_id]
    for _ in range(depth):
        level = [c.pk for c in children_of(level) if c.pk not in seen]
        if not level:
            break
        seen.extend(level)
    return seen


def category_rows(category_ids: list[int], language_id: int) -> dict[int, CategoryDescription]:
    rows = CategoryDescription.objects.filter(
        category_id__in=category_ids, language_id=language_id, is_deleted=False
    ).order_by("-id")
    return {r.category_id: r for r in rows}


def _category_brief(category: Category, desc: CategoryDescription | None) -> dict:
    return {
        "id": category.pk,
        "category_name": desc.category_name if desc else None,
        "parent_id": category.parent_id or 0,
        "slug": desc.slug if desc else None,
    }


def category_context(category: Category | None, *, country_id: int, language_id: int) -> dict:
    """`parent` (up to two levels above, top first) and `active_category` of the category page."""
    if category is None:
        return {"parent": [], "active_category": [{}]}
    chain: list[Category] = []
    node = category
    for _ in range(2):  # Laravel went two levels up
        if not node.parent_id:
            break
        node = Category.objects.filter(pk=node.parent_id, is_deleted=False).first()
        if node is None:
            break
        chain.append(node)
    kids = [c for c in children_of([category.pk]) if c.country_id == country_id]
    rows = category_rows([category.pk, *[c.pk for c in chain], *[c.pk for c in kids]], language_id)
    return {
        "parent": [_category_brief(c, rows.get(c.pk)) for c in reversed(chain)],
        "active_category": [
            {
                "category_id": category.pk,
                "category_name": rows[category.pk].category_name if category.pk in rows else None,
                "slug": rows[category.pk].slug if category.pk in rows else None,
                "child": [_category_brief(c, rows.get(c.pk)) for c in kids],
            }
        ],
    }


def shop_by_category(category: Category | None, *, country_id: int, language_id: int) -> list[dict]:
    """Up to four sub-categories with their pictures (the tiles on a category page)."""
    if category is None:
        return []
    kids = [c for c in children_of([category.pk]) if c.country_id == country_id][:4]
    rows = category_rows([c.pk for c in kids], language_id)
    return [
        {
            **_category_brief(c, rows.get(c.pk)),
            "image_name": rows[c.pk].image_name if c.pk in rows else None,
            "dir_name": rows[c.pk].dir_name if c.pk in rows else None,
        }
        for c in kids
    ]


def attribute_filters(
    category_ids: list[int], *, country_id: int, language_id: int, store_ids: list[int]
) -> list[dict]:
    """The attributes (with every value of each) used by the products shown, for the filter sidebar."""
    if not category_ids:
        return []
    product_ids = visible(country_id=country_id, language_id=language_id, store_ids=store_ids).filter(
        Exists(
            ProductCategoryMapping.objects.filter(
                product_id=OuterRef("product_id"), category_id__in=category_ids, is_deleted=False
            )
        )
    )
    attribute_ids = list(
        ProductAttribute.objects.filter(product_id__in=product_ids.values("product_id"), is_deleted=False)
        .values_list("attribute_id", flat=True)
        .distinct()
    )
    names = dict(
        AttributeDescription.objects.filter(attribute_id__in=attribute_ids, language_id=language_id, is_deleted=False)
        .order_by("-id")
        .values_list("attribute_id", "attribute_name")
    )
    values: dict[int, list[dict]] = {}
    value_rows = AttributeValueDescription.objects.filter(
        attribute_id__in=attribute_ids,
        language_id=language_id,
        is_deleted=False,
        attribute_value__is_deleted=False,
        attribute_value__country_id=country_id,
    ).order_by("attribute_value_id")
    for row in value_rows:
        values.setdefault(row.attribute_id, []).append(
            {"attribute_value_id": row.attribute_value_id, "attribute_value_name": row.attribute_value_name}
        )
    return [
        {"attribute_id": a, "attribute_name": names[a], "attribute_values": values.get(a, [])}
        for a in sorted(attribute_ids)
        if a in names
    ]


def stores_selling_in(category: Category | None, stores: list[NearbyStore], *, country_id: int, language_id: int):
    """`shop_by_store`: the nearby stores that have a product in this exact category, nearest first."""
    if category is None or not stores:
        return []
    selling = set(
        visible(country_id=country_id, language_id=language_id, store_ids=[s.id for s in stores])
        .filter(
            Exists(
                ProductCategoryMapping.objects.filter(
                    product_id=OuterRef("product_id"), category_id=category.pk, is_deleted=False
                )
            )
        )
        .values_list("product__store_id", flat=True)
        .distinct()
    )
    return [{"store_name": s.name, "id": s.id, "distance": s.distance} for s in stores if s.id in selling]


# ---- rows -------------------------------------------------------------------------------------------------------


def top_rated_ids(base: QuerySet, language_id: int, limit: int) -> list[int]:
    """Products of `base` with the best average rating (only reviewed products can be "top rated").

    The average is computed in the database and only `limit` rows come back: it runs on every home page, so it must
    not grow with the number of reviews. Ratings are text ("1".."5"), mapped with CASE, never cast."""
    stars = Case(*[When(rating=str(n), then=Value(n)) for n in range(1, 6)], default=None, output_field=IntegerField())
    rows = (
        Review.objects.filter(
            product_id__in=base.values("product_id"), language_id=language_id, is_deleted=False, parent__isnull=True
        )
        .values("product_id")
        .annotate(average=Avg(stars), votes=Count(stars))
        .filter(votes__gt=0)
        .order_by("-average", "-votes", "-product_id")[:limit]
    )
    return [r["product_id"] for r in rows]


def top_selling_ids(base: QuerySet, limit: int) -> list[int]:
    """Products of `base` bought most often. Cancelled order items do not count."""
    rows = (
        OrderItem.objects.filter(product_id__in=base.values("product_id"))
        .exclude(status="cancelled")
        .values("product_id")
        .annotate(n=Count("id"))
        .order_by("-n", "product_id")[:limit]
    )
    return [r["product_id"] for r in rows]


def recommended(base: QuerySet, keywords: list[str], limit: int) -> list[ProductDescription]:
    """Products whose name is one of the shopper's keywords, else the dearest products."""
    wanted = [k.strip() for k in keywords if k.strip()][:10]
    qs = base
    if wanted:
        names = Q()
        for word in wanted:
            names |= Q(product_name__iexact=word)
        qs = qs.filter(names)
    return list(ordered(qs, "price_desc")[:limit])


def home_rows(*, country_id: int, language_id: int, stores: list[NearbyStore], shopper, keyword: str) -> dict:
    store_ids = [s.id for s in stores]
    base = visible(country_id=country_id, language_id=language_id, store_ids=store_ids)
    if not store_ids:
        return {
            k: []
            for k in ("new_releases", "top_rated", "most_viewed", "recommended", "limited_time_deals", "top_sellers")
        }

    def cards(rows):
        return build_cards(rows, language_id=language_id, shopper=shopper)

    new_releases = cards(list(ordered(base, "latest")[:HOME_ROW_SIZE]))
    rated = by_ids(base, top_rated_ids(base, language_id, HOME_ROW_SIZE))
    sold = by_ids(base, top_selling_ids(base, HOME_ROW_SIZE))
    return {
        "new_releases": new_releases,
        # Laravel's fallbacks when the shop has no reviews / no orders yet: the newest / the most viewed products
        "top_rated": cards(rated or list(ordered(base, "latest")[:HOME_ROW_SIZE])),
        "most_viewed": cards(list(ordered(base, "viewed")[:HOME_ROW_SIZE])),
        "recommended": cards(recommended(base, keyword.split(","), HOME_ROW_SIZE)),
        "limited_time_deals": new_releases,  # Laravel showed the same list under both names
        "top_sellers": cards(sold or list(ordered(base, "viewed")[:HOME_ROW_SIZE])),
    }


# ---- search -----------------------------------------------------------------------------------------------------


def search_terms(text: str) -> list[str]:
    return [t for t in (text or "").replace(",", " ").split() if t][:6]


def search(base: QuerySet, text: str, *, category_ids: list[int] | None = None) -> QuerySet:
    """Every word must appear in the name, keywords, brand or the name of one of the product's categories."""
    qs = base
    for term in (t[:50] for t in search_terms(text)):
        in_category = Exists(
            ProductCategoryMapping.objects.filter(
                product_id=OuterRef("product_id"),
                is_deleted=False,
                category__categorydescription__category_name__icontains=term,
                category__categorydescription__is_deleted=False,
            )
        )
        qs = qs.filter(
            Q(product_name__icontains=term)
            | Q(product_keyword__icontains=term)
            | Q(product__brand__icontains=term)
            | in_category
        )
    if category_ids:
        qs = qs.filter(
            Exists(
                ProductCategoryMapping.objects.filter(
                    product_id=OuterRef("product_id"), category_id__in=category_ids, is_deleted=False
                )
            )
        )
    first = (search_terms(text) or [""])[0][:50]
    rank = (
        Case(When(product_name__istartswith=first, then=Value(0)), default=Value(1), output_field=IntegerField())
        if first
        else Value(1, output_field=IntegerField())
    )  # names that START with the first word come first
    return qs.annotate(_rank=rank).order_by("_rank", "-product__created_at", "-product_id")


def category_of(product_ids: list[int], language_id: int) -> dict[int, tuple[int, str | None]]:
    """{product_id: (category_id, category name)}: the product's first category."""
    rows = ProductCategoryMapping.objects.filter(product_id__in=product_ids, is_deleted=False).order_by("id")
    first: dict[int, int] = {}
    for m in rows:
        first.setdefault(m.product_id, m.category_id)
    names = category_rows(list(set(first.values())), language_id)
    return {pid: (cid, names[cid].category_name if cid in names else None) for pid, cid in first.items()}


def store_names(store_ids: list[int], language_id: int) -> dict[int, str]:
    return dict(
        StoreAddress.objects.filter(store_id__in=store_ids, language_id=language_id)
        .order_by("-id")
        .values_list("store_id", "store_name")
    )


MOST_VISITED_SHOWN = 11


def most_visited_categories(*, country_id: int, language_id: int) -> list[dict]:
    """`most_visited_category`: the first MOST_VISITED_SHOWN top-level categories of the country (header menu).

    Despite its name Laravel never counted visits: it took any 11 top-level categories, in no fixed order, and ignored
    the paging and search fields it read. Here the order is fixed (oldest first) so the menu does not shuffle."""
    rows = (
        CategoryDescription.objects.filter(
            language_id=language_id,
            category__country_id=country_id,
            category__parent__isnull=True,
            category__status=True,
            category__is_deleted=False,
        )
        .select_related("category")
        .order_by("category_id")[:MOST_VISITED_SHOWN]
    )
    return [{"id": r.category_id, "category_name": r.category_name, "parent_id": 0, "slug": r.slug} for r in rows]
