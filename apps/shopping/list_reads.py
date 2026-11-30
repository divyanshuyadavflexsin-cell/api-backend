"""Shopping-list reads of the storefront (Phase 3): the shopper's lists, and the products inside one list."""

from django.conf import settings
from django.db.models import Count, F, Q

from apps.accounts.models import User
from apps.catalog.models import ProductDescription
from apps.catalog.storefront_cards import build_cards
from apps.common.api import laravel_datetime
from apps.common.storefront import direction, number_or_none
from apps.orders.models import OrderItem
from apps.vendors.models import Store, StoreAddress
from apps.vendors.storefront_selectors import nearby_stores

from .list_services import ListError
from .models import SharedShoppingList, ShoppingList, ShoppingListProduct

LIST_SORTS = {"created_at", "updated_at", "name", "id", "is_primary"}
PRODUCT_SORTS = {"price", "special_price", "product_name"}
MAX_KEYWORD = 100


def list_row(row: ShoppingList) -> dict:
    return {
        "id": row.pk,
        "is_primary": row.is_primary,
        "user_id": row.user_id,
        "unique_id": row.unique_id,
        "name": row.name,
        "country_id": row.country_id,
        "language_id": row.language_id,
        "is_deleted": int(row.is_deleted),
        "created_at": laravel_datetime(row.created_at),
        "updated_at": laravel_datetime(row.updated_at),
    }


def lists_of(user: User, *, keyword: str, sort_by: str, order_by: str, language_id: int) -> list[dict]:
    """`GET shopping/list`: the shopper's lists with how many products each holds. A keyword matches the list's name
    or the name of a product in it (and `matched_products` says which, so the page can show why the list appeared)."""
    keyword = keyword.strip()[:MAX_KEYWORD]
    lists = ShoppingList.objects.filter(user=user, is_deleted=False)
    matched: dict[int, list[str]] = {}
    if keyword:
        matching = ProductDescription.objects.filter(language_id=language_id, is_deleted=False).filter(
            Q(product_name__icontains=keyword) | Q(product_keyword__icontains=keyword)
        )
        hits = list(
            ShoppingListProduct.objects.filter(
                shopping_list__user=user,
                shopping_list__is_deleted=False,
                is_deleted=False,
                product_id__in=matching.values("product_id"),
            )
            .values_list("shopping_list_id", "product_id")
            .distinct()
        )
        names = dict(matching.filter(product_id__in={pid for _, pid in hits}).values_list("product_id", "product_name"))
        for list_id, product_id in hits:
            matched.setdefault(list_id, []).append(names.get(product_id) or "")
        lists = lists.filter(Q(name__icontains=keyword) | Q(pk__in=list(matched)))

    column = sort_by if sort_by in LIST_SORTS else "created_at"
    sign = "" if direction(order_by) == "ASC" else "-"
    rows = list(lists.order_by(f"{sign}{column}", "id") if sort_by != "item" else lists.order_by("id"))

    counts = dict(
        ShoppingListProduct.objects.filter(shopping_list__in=[r.pk for r in rows], is_deleted=False)
        .values_list("shopping_list_id")
        .annotate(n=Count("id"))
    )
    out = []
    for row in rows:
        record = list_row(row) | {"item": counts.get(row.pk, 0)}
        if keyword:
            record["matched_products"] = sorted(matched.get(row.pk, []))
        out.append(record)
    if sort_by == "item":
        out.sort(key=lambda r: r["item"], reverse=direction(order_by) != "ASC")
    return out


def readable_list(user: User, list_id: int) -> ShoppingList:
    """A list the shopper may open: their own, or one somebody shared with their e-mail address."""
    found = ShoppingList.objects.filter(pk=list_id, is_deleted=False).first()
    if found is None:
        raise ListError("Shopping list not found.")
    if found.user_id == user.pk:
        return found
    if user.email and SharedShoppingList.objects.filter(shopping_list=found, email__iexact=user.email).exists():
        return found
    raise ListError("Shopping list not found.")  # the same answer as for a list that does not exist


def _stores_of(store_ids: set[int], language_id: int) -> dict[int, list[dict]]:
    mobiles = dict(Store.objects.filter(pk__in=store_ids).values_list("pk", "mobile"))
    addresses: dict[int, list[dict]] = {}
    for a in StoreAddress.objects.filter(store_id__in=store_ids, is_deleted=False).order_by("id"):
        addresses.setdefault(a.store_id, []).append(
            {
                "id": a.pk,
                "store_id": a.store_id,
                "language_id": a.language_id,
                "dir_name": a.dir_name,
                "store_logo": a.store_logo,
                "store_name": a.store_name,
                "latitude": a.latitude,
                "longitude": a.longitude,
                "country_id": a.country_id,
                "state_id": a.state_id,
                "address_line_1": a.address_line_1,
                "address_1": a.address_1,
                "address_2": a.address_2,
                "city": a.city,
                "township": a.township,
                "neighborhood": a.neighborhood,
            }
        )
    return {
        sid: [{"id": sid, "mobile": mobiles.get(sid), "store_address": addresses.get(sid, [])}] for sid in store_ids
    }


def products_in(
    user: User,
    shopping_list: ShoppingList,
    *,
    keyword: str,
    sort_by: str,
    order_by: str,
    page: int,
    per_page: int,
    country_id: int,
    language_id: int,
    lat: float | None,
    lng: float | None,
) -> dict:
    """`POST shopping/list/product/list`: the products of one list, newest position first as the shopper arranged
    them, with their comment, priority and the "needs / has" counters."""
    keyword = keyword.strip()[:MAX_KEYWORD]
    rows = list(
        ShoppingListProduct.objects.filter(shopping_list=shopping_list, is_deleted=False).order_by(
            F("products_order").asc(nulls_first=True), "id"
        )
    )
    head = {
        "app_web_url": settings.APP_WEB_URL,
        "is_primary": shopping_list.is_primary,
        "shopping_list_name": shopping_list.name,
    }
    if not rows:
        return {
            **head,
            "records": [],
            "estimated_total": 0.0,
            "paginate": [{"total_records": 0, "current_page_records": 0}],
        }
    position = {row.product_id: index for index, row in enumerate(rows)}
    by_product = {row.product_id: row for row in rows}

    base = ProductDescription.objects.filter(
        product_id__in=list(position),
        language_id=language_id,
        is_deleted=False,
        product__is_deleted=False,
        product__status=True,
        product__store__is_deleted=False,
        product__store__status=True,
    ).select_related("product")
    if lat is not None and lng is not None:
        near = [s.id for s in nearby_stores(country_id=country_id, language_id=language_id, lat=lat, lng=lng)]
        base = base.filter(product__store_id__in=near)
    if keyword:
        base = base.filter(
            Q(product_name__icontains=keyword)
            | Q(product_keyword__icontains=keyword)
            | Q(description__icontains=keyword)
        )

    descriptions = list(base)
    sign = direction(order_by) != "ASC"
    if sort_by in PRODUCT_SORTS:

        def sort_key(d):
            if sort_by == "product_name":
                return (d.product_name or "").lower()
            number = number_or_none(d.product.special_price)  # "price" means the selling price, as Laravel
            return number if number is not None else -1

        descriptions.sort(key=sort_key, reverse=sign)
    else:
        descriptions.sort(key=lambda d: position[d.product_id])
    total = len(descriptions)
    start = (page - 1) * per_page
    page_rows = descriptions[start : start + per_page]

    cards = build_cards(page_rows, language_id=language_id, shopper=user)
    ids = [c["id"] for c in cards]
    bought = set(
        OrderItem.objects.filter(
            order__user=user,
            product_id__in=ids,
            status="delivered",
            order__language_id=language_id,
            order__country_id=country_id,
        ).values_list("product_id", flat=True)
    )
    stores = _stores_of({c["store_id"] for c in cards}, language_id)
    estimated = 0.0
    for card in cards:
        slp = by_product[card["id"]]
        card["hasPurchased"] = card["id"] in bought
        card["store"] = stores.get(card["store_id"], [])
        card["keyword"] = slp.keyword
        card["shopping_list_id"] = slp.shopping_list_id
        card["shopping_list_comment"] = slp.comment
        card["shopping_list_priority"] = slp.priority
        card["shopping_list_needs"] = slp.needs
        card["shopping_list_has"] = slp.has
        card["added_at"] = slp.created_at.strftime("%b %d, %Y") if slp.created_at else ""
        estimated += float(card["special_price"])
    if sort_by == "customer_review":
        cards.sort(key=lambda c: c["total_review"], reverse=sign)
    return {
        **head,
        "records": cards,
        "estimated_total": estimated,
        "paginate": [{"total_records": total, "current_page_records": len(cards)}],
    }
