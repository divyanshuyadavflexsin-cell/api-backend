"""Cart writes of the storefront (Phase 3): add, change quantity, tick for checkout, remove, save for later, count.

Data shape, kept from Laravel so the imported data and the Angular pages keep working: one `carts` row per product line,
holding one `cart_items` row for a signed-in shopper or one `temp_cart_items` row for a guest. The attribute choices
("Size: M") live in `cart_storage`: Laravel wrote PHP `serialize()` text, new rows are written as JSON, both are read.

What changed on purpose (each one a hole in the Laravel code):
- the price is taken from the catalogue, not from the browser (the request still has to carry one, as before);
- only products that are on sale can be added;
- every call is limited to the caller's own carts (see `identity`);
- quantities are whole numbers from 1 up; a cart has at most 100 lines.
"""

import json
from itertools import islice

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.catalog.models import Product, ProductVariant
from apps.common.php_serialize import read_php_value
from apps.common.storefront import money, number_or_none

from .identity import Owner
from .models import Cart, CartItem, TempCartItem

MAX_LINES = 100
MAX_QUANTITY = 9999
MAX_CHOICES = 30
MAX_SCAN = 200  # entries looked at, valid or not: a body of millions of junk entries costs nothing


class CartError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def item_model(owner: Owner):
    return TempCartItem if owner.is_guest else CartItem


# ---- attribute choices ------------------------------------------------------------------------------------------


def _whole(raw) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 < raw <= 2_147_483_647 else None
    text = str(raw).strip() if raw is not None else ""
    return (
        int(text) if text.isascii() and text.isdigit() and 0 < len(text) <= 10 and int(text) <= 2_147_483_647 else None
    )


def canonical_choices(raw) -> list[tuple[int, int]]:
    """The choices as sorted (attribute id, value id) pairs, from a list, JSON text or PHP-serialized text."""
    data = raw
    if isinstance(raw, str):
        data = read_php_value(raw, default=None)
    if isinstance(data, dict):  # a PHP array with gaps in its keys
        data = list(data.values())
    pairs: dict[int, int] = {}
    for item in islice(data, MAX_SCAN) if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        attribute, chosen = _whole(item.get("attr_id")), _whole(item.get("attribute_value_id"))
        if attribute is not None and chosen is not None:
            pairs[attribute] = chosen
        if len(pairs) >= MAX_CHOICES:
            break
    return sorted(pairs.items())


def storage_text(choices: list[tuple[int, int]]) -> str | None:
    if not choices:
        return None
    return json.dumps([{"attr_id": a, "attribute_value_id": v} for a, v in choices], separators=(",", ":"))


# ---- add -------------------------------------------------------------------------------------------------------


def _on_sale(product_id: int) -> Product | None:
    return Product.objects.filter(
        pk=product_id, is_deleted=False, status=True, store__is_deleted=False, store__status=True
    ).first()


def _catalogue_price(product: Product, variant: ProductVariant | None) -> str:
    """What one unit costs today: the variant's price, else the product's special price, else its list price."""
    for raw in (variant.price if variant else None, product.special_price, product.price):
        number = number_or_none(raw) if raw not in (None, "") else None
        if number is not None and number > 0:
            return money(number)
    return "0.00"


def add_item(
    owner: Owner,
    *,
    product_id: int,
    quantity: int,
    variant_id: int | None,
    selected,
    recurrence_flag: bool | None,
) -> dict:
    """Puts a product in the cart, or adds to the line that already holds the same product with the same choices."""
    if quantity < 1 or quantity > MAX_QUANTITY:
        raise CartError("The quantity must be a whole number between 1 and 9999.")
    with transaction.atomic():
        owner.lock()
        product = _on_sale(product_id)
        if product is None:
            raise CartError("The selected product id is invalid.")
        variant = None
        if variant_id:
            variant = ProductVariant.objects.filter(pk=variant_id, product_id=product.pk, is_deleted=0).first()
            if variant is None:
                raise CartError("The selected product variants is invalid.")
        choices = canonical_choices(selected)
        now = timezone.now()
        model = item_model(owner)

        twin = None
        lines = model.objects.select_related("cart").filter(
            cart__in=owner.carts().filter(is_saved_for_later=0), product_id=product.pk, is_deleted=False
        )
        for line in lines.order_by("id"):
            if canonical_choices(line.cart_storage) == choices and (line.product_variants or None) == (
                variant.pk if variant else None
            ):
                twin = line
                break

        wanted = (twin.quantity if twin is not None else 0) + quantity
        for stock in (variant.quantity if variant else None, product.total_quantity):
            if stock and wanted > stock:  # the same rule as changing the quantity in the cart
                raise CartError("Product is out of stock")

        if twin is not None:
            twin.quantity = min(twin.quantity + quantity, MAX_QUANTITY)
            twin.updated_at = now
            twin.save(update_fields=["quantity", "updated_at"])
            cart, line = twin.cart, twin
            if recurrence_flag is not None:
                cart.has_any_recurrence = 1 if recurrence_flag else 0
                cart.updated_at = now
                cart.save(update_fields=["has_any_recurrence", "updated_at"])
        else:
            if owner.carts().count() >= MAX_LINES:
                raise CartError("Your cart is full.")
            cart = Cart.objects.create(
                user=owner.user,
                unique_id=owner.guest_id,
                has_any_recurrence=1 if recurrence_flag else 0,
                created_at=now,
                updated_at=now,
            )
            line = model.objects.create(
                cart=cart,
                product=product,
                product_variants=variant.pk if variant else None,
                quantity=quantity,
                price=_catalogue_price(product, variant),
                cart_storage=storage_text(choices),
                created_at=now,
                updated_at=now,
            )
    return {
        "cart_id": cart.pk,
        "quantity": line.quantity,
        "price": money(line.price),
        "has_any_recurrence": bool(cart.has_any_recurrence),
        "product_attributes": [{"attr_id": a, "attribute_value_id": v} for a, v in canonical_choices(line.cart_storage)]
        or None,
    }


# ---- the other writes -------------------------------------------------------------------------------------------


def _own_cart(owner: Owner, cart_id: int, *, saved: int | None = None) -> Cart:
    carts = owner.carts().filter(pk=cart_id)
    if saved is not None:
        carts = carts.filter(is_saved_for_later=saved)
    cart = carts.first()
    if cart is None:
        raise CartError("Cart item not found.")
    return cart


def set_quantity(owner: Owner, cart_id: int, quantity: int) -> None:
    """`update-cart-quantity`: the id is the CART id (the Angular page sends `cart_item.cart_id`)."""
    if quantity < 1 or quantity > MAX_QUANTITY:
        raise CartError("The quantity must be a whole number between 1 and 9999.")
    with transaction.atomic():
        owner.lock()
        cart = _own_cart(owner, cart_id)
        line = item_model(owner).objects.filter(cart=cart).first()
        if line is None:
            raise CartError("Cart item not found.")
        if line.product_variants:
            variant = ProductVariant.objects.filter(pk=line.product_variants).only("quantity").first()
            if variant and variant.quantity and quantity > variant.quantity:
                raise CartError("Product is out of stock")
        product = Product.objects.filter(pk=line.product_id).only("total_quantity").first()
        if product and product.total_quantity and quantity > product.total_quantity:
            raise CartError("Product is out of stock")
        line.quantity, line.updated_at = quantity, timezone.now()
        line.save(update_fields=["quantity", "updated_at"])


def set_checkout(owner: Owner, item_id: int, ticked: bool) -> None:
    """`update-cart-item`: tick or untick a line for checkout. The id is the cart ITEM id.

    Guests have no tick (the `temp_cart_items` table has no such column and every guest line counts), so Laravel
    answered "Something went wrong" for them: the same here."""
    if owner.is_guest:
        raise CartError("Something went wrong.")
    with transaction.atomic():
        owner.lock()
        changed = CartItem.objects.filter(pk=item_id, cart__in=owner.carts()).update(
            checkout=ticked, updated_at=timezone.now()
        )
    if not changed:
        raise CartError("Cart item not found.")


def remove(owner: Owner, cart_id: int) -> None:
    """`delete-cart-item/{id}`: the id is the CART id; the line goes with it."""
    with transaction.atomic():
        owner.lock()
        cart = _own_cart(owner, cart_id)
        item_model(owner).objects.filter(cart=cart).delete()
        cart.delete()


def move(owner: Owner, cart_id: int, *, to_saved: bool) -> dict:
    """Between the cart and "save for later"."""
    with transaction.atomic():
        owner.lock()
        try:
            cart = _own_cart(owner, cart_id, saved=0 if to_saved else 1)
        except CartError:
            raise CartError("Cart item not found." if to_saved else "Save for later item not found.") from None
        cart.is_saved_for_later = 1 if to_saved else 0
        cart.updated_at = timezone.now()
        cart.save(update_fields=["is_saved_for_later", "updated_at"])
    return {"cart_id": cart.pk, "is_saved_for_later": cart.is_saved_for_later}


def count(owner: Owner, country_id: int | None = None) -> int:
    """How many lines are in the cart (the badge on the cart icon). Lines saved for later are not counted. With a
    `country_id`, only the lines of that country's products are counted, as the cart shows only those."""
    model = item_model(owner)
    lines = model.objects.filter(cart_id=OuterRef("pk"))
    if country_id is not None:
        lines = lines.filter(product__country_id=country_id)
    has_line = Exists(lines)
    return owner.carts().filter(is_saved_for_later=0).filter(has_line).count()
