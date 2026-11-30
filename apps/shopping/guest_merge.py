"""What a guest put in a cart or a shopping list becomes the shopper's own when they sign in (Laravel
`save_temp_to_cart` and `mergeGuestShoppingList`, called from `user_login` with the browser's `unique_id`).

The `unique_id` is the secret the browser invented for its guest session (a UUID). Anyone who knows it owns that guest
cart, exactly as before; it is checked to look like one so that arbitrary text never reaches a query.
"""

import re

from django.db import transaction
from django.utils import timezone

from .models import Cart, CartItem, ShoppingList, ShoppingListProduct, TempCartItem

_GUEST_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def is_guest_id(raw) -> bool:
    return isinstance(raw, str) and bool(_GUEST_ID.match(raw))


@transaction.atomic
def merge_guest_shopping(unique_id, user) -> None:
    """Moves the guest's carts and lists to `user`. Does nothing when `unique_id` is not a guest id."""
    if not is_guest_id(unique_id):
        return
    from .identity import Owner  # here: identity imports this module

    now = timezone.now()
    Owner(guest_id=unique_id).lock()  # no add-to-cart on either side while the carts are moved
    Owner(user=user).lock()
    guest_carts = list(Cart.objects.select_for_update().filter(unique_id=unique_id, user__isnull=True))
    own_carts = list(
        Cart.objects.filter(user=user, is_deleted=False, is_saved_for_later=0).values_list("pk", flat=True)
    )
    for cart in guest_carts:
        folded = False
        for temp in TempCartItem.objects.filter(cart=cart, is_deleted=False):
            twin = CartItem.objects.filter(
                cart_id__in=own_carts,
                product_id=temp.product_id,
                product_variants=temp.product_variants,
                cart_storage=temp.cart_storage,
                is_deleted=False,
            ).first()
            if twin is not None:  # the same product with the same choices: one line, quantities added
                twin.quantity += temp.quantity
                twin.updated_at = now
                twin.save(update_fields=["quantity", "updated_at"])
                folded = True
            else:
                CartItem.objects.create(
                    cart=cart,
                    product_id=temp.product_id,
                    product_variants=temp.product_variants,
                    quantity=temp.quantity,
                    price=(temp.price or "")[:20],  # the cart line column is shorter than the temporary one
                    cart_storage=temp.cart_storage,
                    created_at=now,
                    updated_at=now,
                )
        TempCartItem.objects.filter(cart=cart).delete()
        if folded and not CartItem.objects.filter(cart=cart).exists():
            cart.delete()  # its only line was added to a twin: no empty cart is left behind
            continue
        cart.user, cart.unique_id, cart.updated_at = user, None, now
        cart.save(update_fields=["user", "unique_id", "updated_at"])

    guest_lists = list(ShoppingList.objects.filter(unique_id=unique_id, user__isnull=True))
    has_primary = ShoppingList.objects.filter(user=user, is_primary=1, is_deleted=False).exists()
    for shopping_list in guest_lists:
        ShoppingListProduct.objects.filter(shopping_list=shopping_list).update(user=user, unique_id=None)
        shopping_list.user, shopping_list.unique_id = user, None
        if has_primary and shopping_list.is_primary == 1:
            shopping_list.is_primary = 0  # one primary list per shopper
        shopping_list.updated_at = now
        shopping_list.save(update_fields=["user", "unique_id", "is_primary", "updated_at"])
