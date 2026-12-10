"""Public storefront catalogue endpoints (storefront migration, Phase 1).

All of them are PUBLIC (a shopper browses without signing in), rate limited per client, read only (the one write is the
product page's view counter) and built on `PublicStorefrontView`, which recognises a signed-in shopper without ever
failing on a stale token. The business rules live in the storefront_* modules; these views only read the request.
"""

from django.conf import settings
from django.core.cache import cache
from django.db.models import Case, F, IntegerField, Value, When
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.common.api import fail, ok
from apps.common.storefront import (
    PublicStorefrontView,
    ascii_int,
    body,
    clean_text,
    country_id,
    direction,
    int_list,
    language_id,
    location,
    page_params,
    positive_int,
    value,
)
from apps.vendors.storefront_selectors import nearby_stores

from . import storefront_options as options
from . import storefront_selectors as sel
from .models import Product, ProductDescription
from .storefront_cards import build_cards, review_stats
from .storefront_detail import product_detail
from .storefront_variants import Pick, options_for, variant_for

MAX_VARIANT_PICKS = 8
SEARCH_TEXT_MAX = 100


def _slug(raw: str) -> str:
    """The app builds `see_moreproduct/slug=<slug>`: the `slug=` prefix is not part of the slug."""
    raw = clean_text(raw)
    return raw[len("slug=") :] if raw.startswith("slug=") else raw


def _filters(request, **extra) -> sel.Filters:
    return sel.Filters(
        min_price=value(request, "min_price"),
        max_price=value(request, "max_price"),
        min_discount=value(request, "min_discount"),
        max_discount=value(request, "max_discount"),
        store_ids=tuple(int_list(value(request, "store_id"))),
        attribute_ids=tuple(int_list(value(request, "selected_attributes"))),
        value_ids=tuple(int_list(value(request, "selected_attributes_value"))),
        **extra,
    )


class HomeView(PublicStorefrontView):
    """POST home {lat, lng, keyword}: the rows of the home page (new, top rated, most viewed, ...).

    `lat`/`lng` are optional here (without them every store of the country is offered). Laravel pasted them into
    SQL; here they are parsed as numbers and anything else is ignored."""

    def post(self, request):
        lat, lng = location(request)
        lang, country = language_id(request), country_id(request)
        stores = nearby_stores(country_id=country, language_id=lang, lat=lat, lng=lng)
        rows = sel.home_rows(
            country_id=country,
            language_id=lang,
            stores=stores,
            shopper=self.shopper,
            keyword=str(value(request, "keyword", ""))[:200],
        )
        return Response({"status": True, "products": rows, "code": 200})


class CategoryProductsView(PublicStorefrontView):
    """POST get_product_by_category/{slug} {lat, lng, filters, sort, page}: the category page."""

    def post(self, request, slug: str):
        lat, lng = location(request)
        if value(request, "lat") is None:
            return fail("The latitude field is required.")
        if value(request, "lng") is None:
            return fail("The longitude field is required.")
        if lat is None or lng is None:
            return fail("The latitude and longitude must be valid coordinates.")

        lang, country = language_id(request), country_id(request)
        page, per_page, offset = page_params(request)
        sort = direction(value(request, "sort"))
        slug = _slug(slug)
        category = sel.category_by_slug(slug)
        ids = sel.scope_ids(category) if category else []
        stores = nearby_stores(country_id=country, language_id=lang, lat=lat, lng=lng)
        store_ids = [s.id for s in stores]

        base = sel.visible(country_id=country, language_id=lang, store_ids=store_ids)
        in_category = sel.filtered(base, sel.Filters(category_ids=tuple(ids))) if ids else base.none()

        def cards(rows):
            return build_cards(rows, language_id=lang, shopper=self.shopper)

        by_price = "price_asc" if sort == "ASC" else "price_desc"
        listing = sel.filtered(in_category, _filters(request))
        listing = sel.ordered(listing, by_price if value(request, "sort_by") == "price" else "latest")
        rows, total = sel.page_of(listing, offset=offset, limit=per_page)
        top_row = cards(list(sel.ordered(in_category, by_price)[: sel.CATEGORY_ROW_SIZE]))

        products = {
            "top_rated": cards(sel.by_ids(in_category, sel.top_rated_ids(in_category, lang, sel.HOME_ROW_SIZE))),
            "top_seller_products": top_row,
            "best_price_products": cards(list(sel.ordered(in_category, "price_desc")[: sel.HOME_ROW_SIZE])),
            "shop_by_category": sel.shop_by_category(category, country_id=country, language_id=lang),
            "recommended_for_you": top_row,
            "attributes_filter": sel.attribute_filters(ids, country_id=country, language_id=lang, store_ids=store_ids),
            "product_list": cards(rows),
            "shop_by_store": sel.stores_selling_in(category, stores, country_id=country, language_id=lang),
            "brand": [],
            **sel.category_context(category, country_id=country, language_id=lang),
        }
        paginate = [{"total_records": total, "current_page_records": len(rows)}]
        return Response({"status": True, "products": products, "paginate": paginate, "code": 200})


class ProductDetailView(PublicStorefrontView):
    """GET get_product_details/{slug}: everything the product page shows. A draft or disabled product is "not found"."""

    VIEW_WINDOW_SECONDS = 1800

    def _count_view(self, request, product_id: int) -> None:
        """+1 on the view counter, at most once per visitor and product per 30 minutes (the counter ranks "most
        viewed", so refreshing the page 1000 times must not decide the home page). Atomic: no lost updates."""
        visitor = ScopedRateThrottle().get_ident(request)
        if cache.add(f"viewed:{visitor}:{product_id}", 1, self.VIEW_WINDOW_SECONDS):
            Product.objects.filter(pk=product_id).update(viewed=F("viewed") + 1)

    def get(self, request, slug: str):
        record = product_detail(slug=clean_text(slug)[:255], language_id=language_id(request), shopper=self.shopper)
        if record is None:
            return Response({"status": True, "records": "No record found", "code": 200})
        self._count_view(request, record["id"])
        return Response({"status": True, "app_web_url": settings.APP_WEB_URL, "records": [record], "code": 200})


class VariantByProductView(PublicStorefrontView):
    """POST get_variant_by_product {attribute: [{product_id, attribute_id, attribute_value_id}]}."""

    def post(self, request):
        raw = body(request).get("attribute")
        if not isinstance(raw, list) or not raw:
            return fail("The attribute field is required.")
        if len(raw) > MAX_VARIANT_PICKS:
            return fail(f"The attribute may not have more than {MAX_VARIANT_PICKS} items.")
        picks = []
        for index, item in enumerate(raw):
            ids = {
                k: ascii_int(item.get(k)) if isinstance(item, dict) else None
                for k in ("product_id", "attribute_id", "attribute_value_id")
            }
            for name, number in ids.items():
                if not number:
                    return fail(f"The attribute.{index}.{name} field is required.")
            picks.append(Pick(**ids))
        if len({p.product_id for p in picks}) > 1:
            return fail("All attribute rows must belong to the same product.")
        lang, country = language_id(request), country_id(request, allow_body=True)
        selected, records = variant_for(picks=picks, language_id=lang, country_id=country)
        # the stock of every option, so the page can hide what is sold out or switched off (a product that is not on
        # sale has no `selected` and no `records`, and no options either)
        options = options_for(picks=picks, language_id=lang, country_id=country) if selected or records else []
        return Response({"status": True, "records": records, "selected": selected, "options": options, "code": 200})


class SearchProductView(PublicStorefrontView):
    """POST search_product {search_text, category?, lat?, lng?}: search by name, keyword, brand or category.

    Laravel sent the text to Algolia with a key hard-coded in the PHP file. The search now runs on our own database
    (no third party, no key to leak). It matches whole words anywhere in the name, keywords, brand or category name."""

    throttle_scope = "search"

    def post(self, request):
        text = str(value(request, "search_text", "")).strip()[:SEARCH_TEXT_MAX]
        empty = {"status": True, "records": [], "filter": {"brand": [], "category": [], "attribute": []}, "code": 200}
        if not sel.search_terms(text):
            return Response(empty)
        lat, lng = location(request)
        lang, country = language_id(request), country_id(request)
        stores = nearby_stores(country_id=country, language_id=lang, lat=lat, lng=lng)
        category = ascii_int(value(request, "category"))
        base = sel.visible(country_id=country, language_id=lang, store_ids=[s.id for s in stores])
        found = sel.search(base, text, category_ids=sel.descendant_ids(category) if category else None)
        rows = list(found[: sel.MAX_SEARCH_RESULTS])

        cards = build_cards(rows, language_id=lang, shopper=self.shopper)
        categories = sel.category_of([c["id"] for c in cards], lang)
        for card in cards:
            card["category_id"], card["category_name"] = categories.get(card["id"], (None, None))
        brands = list(dict.fromkeys(c["store_name"] for c in cards if c["store_name"]))
        names = list(dict.fromkeys(c["category_name"] for c in cards if c["category_name"]))
        return Response(
            {
                "status": True,
                "records": cards,
                "filter": {"brand": brands, "category": names, "attribute": []},
                "code": 200,
            }
        )


class SearchListView(PublicStorefrontView):
    """GET product/search-list?keyword=&limit=: the suggestion list under the search box."""

    throttle_scope = "search"

    def get(self, request):
        keyword = str(value(request, "keyword", "")).strip()[:SEARCH_TEXT_MAX]
        if not keyword:
            return ok(records=[])
        lang, country = language_id(request), country_id(request)
        limit = positive_int(value(request, "limit"), 50, 200)
        english = 1
        langs = [lang] if lang == english else [lang, english]
        rank = Case(
            When(product_name__istartswith=keyword, then=Value(0)), default=Value(1), output_field=IntegerField()
        )
        found = (
            ProductDescription.objects.filter(
                language_id__in=langs,
                is_deleted=False,
                product_name__icontains=keyword,
                product__is_deleted=False,
                product__status=True,
                product__country_id=country,
                product__store__is_deleted=False,
                product__store__status=True,
            )
            .select_related("product")
            .annotate(_rank=rank)
            .order_by("_rank", "-product_id", "language_id")
        )
        picked: dict[int, ProductDescription] = {}
        for d in found[: limit * len(langs)]:  # the shopper's language wins over the English fallback
            current = picked.get(d.product_id)
            if current is None or (d.language_id == lang and current.language_id != lang):
                picked[d.product_id] = d
        chosen = list(picked.values())[:limit]

        stats = review_stats([d.product_id for d in chosen], lang)
        names = sel.store_names([d.product.store_id for d in chosen], lang)
        fallback = sel.store_names([d.product.store_id for d in chosen], english)

        records = [
            {
                "product_id": d.product_id,
                "product_name": d.product_name,
                "store_name": names.get(d.product.store_id) or fallback.get(d.product.store_id),
                "featured_image_name": d.featured_image_name,
                "featured_dir_name": d.featured_dir_name,
                "base_price": d.product.price,
                "discounted_price": d.product.special_price,
                "discount": d.discount,
                "discount_type": d.discount_type,
                "avg_rating": round(stats.get(d.product_id, (0, 0))[0], 1),
                "total_reviews": stats.get(d.product_id, (0, 0))[1],
            }
            for d in chosen
        ]
        return ok(records=records)


class SeeMoreProductView(PublicStorefrontView):
    """POST see_moreproduct/{slug} {key, filters, sort, page}: a full, paged list behind a home / category row."""

    def post(self, request, slug: str):
        lang, country = language_id(request), country_id(request)
        page, per_page, offset = page_params(request)
        lat, lng = location(request)
        slug = _slug(slug)
        everything = slug in ("", "any-department")
        category = None if everything else sel.category_by_slug(slug)

        stores = nearby_stores(country_id=country, language_id=lang, lat=lat, lng=lng)
        base = sel.visible(country_id=country, language_id=lang, store_ids=[s.id for s in stores])
        if category:
            base = sel.filtered(base, sel.Filters(category_ids=tuple(sel.scope_ids(category))))
        elif not everything:
            base = base.none()  # an unknown or disabled category shows nothing, not the whole shop
        listing = sel.filtered(base, _filters(request))

        key = str(value(request, "key", "")).strip().lower().replace(" ", "_").replace("-", "_")
        by_price = "price_asc" if direction(value(request, "sort")) == "ASC" else "price_desc"
        if not key:
            rows, total = [], 0
        else:  # "most viewed" sorts by views; every other row is the shopper's price sort (as Laravel)
            rows, total = sel.page_of(
                sel.ordered(listing, "viewed" if key == "most_viewed" else by_price), offset=offset, limit=per_page
            )

        everywhere = nearby_stores(country_id=country, language_id=lang, lat=None, lng=None)
        data = {
            "shop_by_store": [
                {"store_name": s["store_name"], "id": s["id"]}
                for s in sel.stores_selling_in(category, everywhere, country_id=country, language_id=lang)
            ],
            "brand": [],
            **{k: v for k, v in sel.category_context(category, country_id=country, language_id=lang).items()},
        }
        return Response(
            {
                "status": True,
                "products": build_cards(rows, language_id=lang, shopper=self.shopper),
                "data": data,
                "paginate": [{"total_records": total, "current_page_records": len(rows)}],
                "code": 200,
            }
        )


class SeeMoreOptionsView(PublicStorefrontView):
    """GET see_more_options?product_id=|slug=&color=&style=&page=: products that look like this one."""

    throttle_scope = "search"  # it scores up to 2000 candidates: as costly as a search

    def get(self, request):
        product_id, slug = ascii_int(value(request, "product_id")), str(value(request, "slug", "")).strip()[:255]
        if value(request, "product_id") is not None and not product_id:
            return fail("The product id must be an integer.")
        if not product_id and not slug:
            return fail("The product id field is required when slug is not present.")
        lang = language_id(request)
        anchor = options.find_product(product_id=product_id, slug=slug, language_id=lang)
        if anchor is None:
            return fail("Product not found")
        _, per_page, offset = page_params(request)
        result = options.see_more_options(
            anchor=anchor,
            language_id=lang,
            shopper=self.shopper,
            colors_wanted=options.terms_of(value(request, "color")),
            styles_wanted=options.terms_of(value(request, "style")),
            offset=offset,
            limit=per_page,
        )
        return Response(
            {
                "status": True,
                "products": result["products"],
                "data": result["data"],
                "paginate": [{"total_records": result["total"], "current_page_records": len(result["products"])}],
                "code": 200,
            }
        )


class MostVisitedCategoryView(PublicStorefrontView):
    """POST most_visited_category: the top-level categories of the header menu (first 11 of the country)."""

    def post(self, request):
        records = sel.most_visited_categories(country_id=country_id(request), language_id=language_id(request))
        return Response({"status": True, "records": records, "code": 200})

    get = post
