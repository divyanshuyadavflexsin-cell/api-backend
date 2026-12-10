"""`get-cart` and `get-save-for-later`: what the cart page draws.

The answer keeps Laravel's shape exactly (`records.cart[].cart_item`, `records.items_in_your_shopping_list`,
`records.customer_also_viewed`, `order_detials` with that spelling) because the Angular page reads those names. Two
things differ on purpose: the owner is the token or guest id (never a `user_id` in the body), and Laravel's habit of
writing to the database while reading the cart (copying guest cart products into a guest list) is gone: that happens
when the product is added.

Money is computed like Laravel did (floats, rounded at the end) so the totals match to the cent.
"""

from decimal import ROUND_HALF_UP, Decimal

from apps.accounts.models import User
from apps.catalog.models import (
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductDescription,
    ProductVariant,
    ProductVariantDescription,
    ProductVariantImage,
)
from apps.catalog.storefront_cards import build_cards, review_stats
from apps.catalog.storefront_selectors import ordered, visible
from apps.common.api import laravel_datetime
from apps.common.html import clean_html
from apps.common.storefront import money, number_or_none
from apps.configuration.models import AppSetting
from apps.orders.models import OrderItem
from apps.payments.models import Discount
from apps.vendors.storefront_selectors import nearby_stores

from .cart_services import canonical_choices, item_model
from .identity import Owner
from .models import ShoppingList, ShoppingListProduct
from .storefront_selectors import added_list_ids

FIXED = {"fix", "reparar"}  # the "amount off" discount type, in English and Spanish
SHOPPING_LISTS_SHOWN = 10
LIST_PRODUCTS_SHOWN = 50
ALSO_VIEWED = 4


def php_round(number: float, places: int = 2) -> float:
    return float(Decimal(repr(number)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def number_format(number: float) -> str:
    """PHP `number_format($n, 2)`: thousands separated by commas."""
    return f"{Decimal(repr(number)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _float(raw) -> float:
    number = number_or_none(raw) if raw not in (None, "") else None
    return float(number) if number is not None else 0.0


def _text_price(raw) -> str:
    return money(raw)


# ---- batches ----------------------------------------------------------------------------------------------------


def _added_ids(owner: Owner, product_ids: list[int]) -> dict[int, str]:
    if owner.user is not None:
        return added_list_ids(owner.user, product_ids)
    if not product_ids:
        return {}
    rows = ShoppingListProduct.objects.filter(
        product_id__in=product_ids,
        is_deleted=False,
        shopping_list__is_deleted=False,
        shopping_list__unique_id=owner.guest_id,
        shopping_list__user__isnull=True,
    ).values_list("product_id", "shopping_list_id")
    grouped: dict[int, set[int]] = {}
    for product_id, list_id in rows:
        grouped.setdefault(product_id, set()).add(list_id)
    return {pid: ",".join(str(i) for i in sorted(ids)) for pid, ids in grouped.items()}


def _attribute_rows(pairs: set[tuple[int, int]], language_id: int):
    attributes = {a for a, _ in pairs}
    values = {v for _, v in pairs}
    live_attributes = {
        d.attribute_id: d.attribute_name
        for d in AttributeDescription.objects.filter(
            attribute_id__in=attributes, language_id=language_id, attribute__is_deleted=False
        )
    }
    live_values = {v.pk: v for v in AttributeValue.objects.filter(pk__in=values, is_deleted=False)}
    names = {
        (d.attribute_id, d.attribute_value_id): d.attribute_value_name
        for d in AttributeValueDescription.objects.filter(
            attribute_id__in=attributes, attribute_value_id__in=values, language_id=language_id
        )
    }
    return live_attributes, live_values, names


def _variants(ids: set[int], language_id: int, country_id: int) -> dict[int, dict]:
    rows = {v.pk: v for v in ProductVariant.objects.filter(pk__in=ids, is_deleted=0)}
    described = {
        d.variant_id: d
        for d in ProductVariantDescription.objects.filter(
            variant_id__in=list(rows), language_id=language_id, country_id=country_id
        ).order_by("-id")
    }
    pictures: dict[int, ProductVariantImage] = {}
    for image in ProductVariantImage.objects.filter(variant_id__in=list(rows), is_deleted=0).order_by("-id"):
        pictures[image.variant_id] = image
    # Laravel needed the description row (language and country) to use the variant at all
    return {
        pk: {"row": rows[pk], "description": described[pk], "image": pictures.get(pk)} for pk in rows if pk in described
    }


# ---- the recurring-discount arithmetic ---------------------------------------------------------------------------


def _discount_amounts(offer: dict, line_total: float, quantity: int) -> tuple[float, float]:
    """(first order discount, later order discount) of one line."""

    def amount(kind: str, size: float) -> float:
        return line_total * size / 100 if str(kind).lower() == "percentage" else size * quantity

    return (
        amount(offer.get("first_order_type") or "percentage", _float(offer.get("first_order_value"))),
        amount(offer.get("recurring_type") or "percentage", _float(offer.get("recurring_value"))),
    )


# ---- the cart ---------------------------------------------------------------------------------------------------


def _stock_label(product: Product | None) -> str:
    return "In stock" if product is not None and (product.total_quantity or product.quantity) else "Out of stock"


def build(
    owner: Owner,
    *,
    saved: bool,
    offers: dict[int, dict],
    country_id: int,
    language_id: int,
    lat: float | None,
    lng: float | None,
    only_product: int | None = None,
    totals_out: dict | None = None,
    extras: bool = True,
) -> tuple[dict, dict]:
    """(`records`, `order_detials`) for the owner's cart, or for their "save for later" shelf.

    `only_product` limits it to one product (the checkout's "buy now"). `totals_out`, when given, is filled with the
    unformatted numbers the order is priced from (subtotal, discounts, taxes, quantity, recurring totals), so the
    checkout, the payment preview and the order itself all use the same figures."""
    model = item_model(owner)
    carts = list(owner.carts().filter(is_saved_for_later=1 if saved else 0).order_by("id"))
    lines: dict[int, object] = {}
    for line in model.objects.filter(cart__in=carts).order_by("id"):
        lines.setdefault(line.cart_id, line)
    carts = [c for c in carts if c.pk in lines]  # a cart without a line is skipped, as before
    if only_product:
        carts = [c for c in carts if lines[c.pk].product_id == only_product]

    products = {
        p.pk: p
        for p in Product.objects.filter(pk__in={lines[c.pk].product_id for c in carts}, is_deleted=False)
    }
    # The cart shows (and checkout charges) only the products of the shopper's country: a line added under another
    # country stays in the cart and comes back when the shopper returns to that country. A deleted product has no row
    # here and is kept, as before.
    carts = [
        c
        for c in carts
        if lines[c.pk].product_id not in products or products[lines[c.pk].product_id].country_id == country_id
    ]
    product_ids = list({lines[c.pk].product_id for c in carts})
    products = {pk: p for pk, p in products.items() if pk in product_ids}
    descriptions = {
        d.product_id: d
        for d in ProductDescription.objects.filter(product_id__in=product_ids, language_id=language_id).order_by("-id")
    }
    kinds = dict(
        Discount.objects.filter(pk__in={d.discount_type for d in descriptions.values() if d.discount_type}).values_list(
            "pk", "discount_type"
        )
    )
    sellers = dict(
        User.objects.filter(pk__in={p.created_by for p in products.values()}).values_list("pk", "first_name")
    )
    variants = _variants(
        {lines[c.pk].product_variants for c in carts if lines[c.pk].product_variants}, language_id, country_id
    )
    storages = {c.pk: canonical_choices(lines[c.pk].cart_storage) for c in carts}
    attribute_names, attribute_values, value_names = _attribute_rows(
        {pair for pairs in storages.values() for pair in pairs}, language_id
    )
    in_lists = _added_ids(owner, product_ids)
    bought: set[int] = set()
    if owner.user is not None:
        bought = set(
            OrderItem.objects.filter(order__user=owner.user, product_id__in=product_ids)
            .exclude(status="cancelled")
            .values_list("product_id", flat=True)
        )

    subtotal = discounts = taxes = recurring_total = next_total = 0.0
    quantity_total = 0
    discount_type = ""
    tax_breakdown: list[dict] = []
    cart_rows: list[dict] = []

    for cart in carts:
        line = lines[cart.pk]
        product, described = products.get(line.product_id), descriptions.get(line.product_id)
        if described is None:
            product = None  # Laravel's query needed the description in this language
        ticked = True if owner.is_guest else bool(line.checkout)
        qty = int(line.quantity)
        offer = offers.get(line.product_id)
        is_recurring = offer is not None
        repeat = line.product_id in bought
        phase = "recurring" if is_recurring and repeat else "first_order"

        variant = variants.get(line.product_variants) if line.product_variants else None
        unit = _float(line.price)
        if variant and _float(variant["row"].price) > 0:
            unit = _float(variant["row"].price)
        elif product is not None and _float(product.price) > 0:
            unit = _float(product.price)

        line_total = 0.0
        if ticked:
            quantity_total += qty
            line_total = unit * qty
            subtotal += line_total

        applied = first_discount = next_discount = 0.0  # the discount of this line, and its recurring parts
        tax_rate = tax_amount = 0.0
        if product is not None and not is_recurring:
            kind = kinds.get(described.discount_type) if described.discount_type else None
            if kind:
                discount_type = kind
                if ticked:
                    if kind.lower() in FIXED:
                        applied = (described.discount or 0) * qty
                    else:
                        applied = line_total * (described.discount or 0) / 100
                    discounts += applied
        if is_recurring and ticked:
            first_discount, next_discount = _discount_amounts(offer, line_total, qty)
            applied = next_discount if phase == "recurring" else first_discount
            discounts += applied
            recurring_total += applied
            next_total += next_discount
        if product is not None and ticked and (product.tax_on_product or 0) != 0:
            tax_rate = float(product.tax_on_product)
            tax_amount = (line_total - applied) * tax_rate / 100
            taxes += tax_amount

        name = (described.product_name if product is not None else "") or ""
        image = (described.featured_image_name if product is not None else "") or ""
        directory = (described.featured_dir_name if product is not None else "") or ""
        if variant:
            name = variant["description"].product_name
            picture = variant["image"]
            image = (picture.image_name if picture and picture.image_name else image) or ""
            directory = (picture.dir_name if picture and picture.dir_name else directory) or ""
        if tax_rate != 0:
            tax_breakdown.append(
                {
                    "cart_item_id": line.pk,
                    "product_id": line.product_id,
                    "product_name": name,
                    "tax_percentage": tax_rate,
                    "tax_amount": f"{tax_amount:.2f}",
                }
            )

        per_unit = max(1, qty)
        first_price = max(0.0, unit - first_discount / per_unit)
        next_price = max(0.0, unit - next_discount / per_unit)
        applied_price = max(0.0, unit - applied / per_unit)

        attributes, resolved = [], []
        for attribute_id, value_id in storages[cart.pk]:
            value = attribute_values.get(value_id)
            label = value_names.get((attribute_id, value_id))
            if value is None or label is None:
                continue
            resolved.append(
                {
                    "id": value.pk,
                    "attribute_id": attribute_id,
                    "product_id": value.product_id,
                    "country_id": value.country_id,
                    "image_name": value.image_name,
                    "dir_name": value.dir_name,
                    "is_deleted": 0,
                    "created_at": laravel_datetime(value.created_at),
                    "updated_at": laravel_datetime(value.updated_at),
                    "attribute_value_id": value_id,
                    "attribute_value_name": label,
                    "attribute_name": attribute_names.get(attribute_id),
                }
            )
            attributes.append(
                {
                    "attribute_id": attribute_id,
                    "attribute_value_id": value_id,
                    "attribute_name": attribute_names.get(attribute_id),
                    "attribute_value_name": label,
                }
            )

        item = {
            "id": line.pk,
            "cart_id": line.cart_id,
            "product_id": line.product_id,
            "product_variants": line.product_variants,
            "quantity": qty,
            "price": money(unit) if is_recurring else (_text_price(line.price) if owner.user else line.price),
            "cart_storage": resolved if storages[cart.pk] and resolved else [],
            "checkout": ticked,
            "is_deleted": 0,
            "created_at": laravel_datetime(line.created_at),
            "updated_at": laravel_datetime(line.updated_at),
            "product_name": name,
            "image_name": image,
            "dir_name": directory,
            "sold_by": (sellers.get(product.created_by) or "") if product is not None else "",
            "max_quantity": product.total_quantity if product is not None else "",
            "min_quantity": product.quantity if product is not None else "",
            "added_shopping_list_ids": in_lists.get(line.product_id) if product is not None else [],
            "tax_percentage": tax_rate,
            "tax_amount": f"{tax_amount:.2f}",
            "has_any_recurrence": bool(cart.has_any_recurrence),
            "is_recurring": is_recurring,
            "is_repeat_purchase": repeat,
            "discount_phase": phase if is_recurring else "product",
            "recurring_discount": f"{applied if is_recurring else 0:.2f}",
            "first_order_discount": f"{first_discount:.2f}",
            "next_order_discount": f"{next_discount:.2f}",
            "recurring_details": {**offer, "discount_phase": phase} if is_recurring else None,
            "original_price": f"{unit:.2f}",
            "discounted_price": f"{applied_price:.2f}",
            "first_order_price": f"{first_price:.2f}",
            "next_order_price": f"{next_price:.2f}",
            "attributes": attributes,
        }
        cart_rows.append(
            {
                "id": cart.pk,
                "user_id": cart.user_id,
                "unique_id": cart.unique_id,
                "is_deleted": 0,
                "is_saved_for_later": cart.is_saved_for_later,
                "has_any_recurrence": bool(cart.has_any_recurrence),
                "created_at": laravel_datetime(cart.created_at),
                "updated_at": laravel_datetime(cart.updated_at),
                "stock": _stock_label(product),
                "cart_item": item,
            }
        )

    settings_row = AppSetting.objects.filter(pk=1).first()
    discounts_rounded = php_round(discounts)
    if totals_out is not None:
        totals_out.update(
            subtotal=subtotal,
            discounts=discounts_rounded,
            taxes=taxes,
            quantity=quantity_total,
            recurring=recurring_total,
            next_recurring=next_total,
            discount_type=discount_type,
            tax_breakdown=tax_breakdown,
        )
    total = php_round(subtotal - discounts_rounded)
    order_details = {
        "items_quantity": quantity_total,
        "theians_used": str(settings_row.theians_used_cost) if settings_row else "0.00",
        "sub_total": number_format(subtotal),
        "delivery": "free",
        "discounts": number_format(discounts_rounded),
        "discountType": discount_type,
        "estimated_taxes": taxes,
        "tax_value": php_round(taxes),
        "tax_breakdown": tax_breakdown,
        "estimated_total": php_round(total + taxes),
        "is_recurring": bool(offers),
        "recurring_discount": f"{recurring_total:.2f}",
        "first_order_discount": f"{recurring_total:.2f}",
        "next_order_discount": f"{next_total:.2f}",
        "recurring_details": list(offers.values()),
    }
    records = {"cart": cart_rows}
    if extras:  # the cart page also draws the shopping lists and suggestions; the checkout does not
        records["items_in_your_shopping_list"] = _shopping_lists(owner, language_id)
        records["customer_also_viewed"] = _also_viewed(
            owner, country_id=country_id, language_id=language_id, lat=lat, lng=lng
        )
    return records, order_details


# ---- the lists and suggestions that ride along -----------------------------------------------------------------------


def _shopping_lists(owner: Owner, language_id: int) -> list[dict]:
    lists = list(owner.lists().order_by("-created_at", "-id")[:SHOPPING_LISTS_SHOWN])
    if not lists:
        return []
    rows: dict[int, list[ShoppingListProduct]] = {}
    for row in ShoppingListProduct.objects.filter(shopping_list__in=lists, is_deleted=False).order_by("id"):
        bucket = rows.setdefault(row.shopping_list_id, [])
        if len(bucket) < LIST_PRODUCTS_SHOWN:
            bucket.append(row)
    ids = list({r.product_id for bucket in rows.values() for r in bucket})
    products = {p.pk: p for p in Product.objects.filter(pk__in=ids, is_deleted=False)}
    described = {
        d.product_id: d
        for d in ProductDescription.objects.filter(product_id__in=ids, language_id=language_id).order_by("-id")
    }
    stats = review_stats(ids, language_id)
    in_lists = _added_ids(owner, ids)
    return [_list_with_products(sl, rows.get(sl.pk, []), products, described, stats, in_lists) for sl in lists]


def _list_with_products(
    shopping_list: ShoppingList, rows, products: dict, described: dict, stats: dict, in_lists: dict
) -> dict:
    out = []
    for row in rows:
        product, description = products.get(row.product_id), described.get(row.product_id)
        average, count = stats.get(row.product_id, (0, 0))
        out.append(
            {
                "id": row.pk,
                "user_id": row.user_id,
                "unique_id": row.unique_id,
                "keyword": row.keyword,
                "shopping_list_id": row.shopping_list_id,
                "product_id": row.product_id,
                "language_id": row.language_id,
                "country_id": row.country_id,
                "comment": row.comment,
                "priority": row.priority,
                "products_order": row.products_order,
                "needs": row.needs,
                "has": row.has,
                "is_deleted": 0,
                "created_at": laravel_datetime(row.created_at),
                "updated_at": laravel_datetime(row.updated_at),
                "product": None
                if product is None
                else {
                    "id": product.pk,
                    "store_id": product.store_id,
                    "country_id": product.country_id,
                    "product_sku": product.product_sku,
                    "price": money(product.price),
                    "special_price": product.special_price,
                    "quantity": product.quantity,
                    "total_quantity": product.total_quantity,
                    "brand": product.brand,
                    "tax_on_product": product.tax_on_product,
                    "created_by": product.created_by,
                    "status": int(product.status),
                    "product_description": None
                    if description is None
                    else {
                        "id": description.pk,
                        "product_id": description.product_id,
                        "language_id": description.language_id,
                        "product_name": description.product_name,
                        "slug": description.slug,
                        "product_code": description.product_code,
                        "product_keyword": description.product_keyword,
                        "featured_image_name": description.featured_image_name,
                        "featured_dir_name": description.featured_dir_name,
                        "bar_code": description.bar_code,
                        "discount": description.discount,
                        "discount_type": description.discount_type,
                        "description": clean_html(description.description),
                    },
                    "added_shopping_list_ids": in_lists.get(product.pk, []),
                    "avg_rating": average,
                    "total_review": count,
                },
            }
        )
    return {
        "id": shopping_list.pk,
        "is_primary": shopping_list.is_primary,
        "user_id": shopping_list.user_id,
        "unique_id": shopping_list.unique_id,
        "name": shopping_list.name,
        "country_id": shopping_list.country_id,
        "language_id": shopping_list.language_id,
        "is_deleted": 0,
        "created_at": laravel_datetime(shopping_list.created_at),
        "updated_at": laravel_datetime(shopping_list.updated_at),
        "shopping_list_products": out,
    }


def _also_viewed(
    owner: Owner, *, country_id: int, language_id: int, lat: float | None, lng: float | None
) -> list[dict]:
    """ "Customers also viewed": the four most viewed products, near the shopper when their position is known."""
    store_ids = None
    if lat is not None and lng is not None:
        near = [s.id for s in nearby_stores(country_id=country_id, language_id=language_id, lat=lat, lng=lng)]
        store_ids = near or None  # no store near: as Laravel, look everywhere
    base = visible(country_id=country_id, language_id=language_id, store_ids=store_ids)
    return build_cards(list(ordered(base, "viewed")[:ALSO_VIEWED]), language_id=language_id, shopper=owner.user)
