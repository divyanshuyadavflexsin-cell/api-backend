"""Whose cart or list is this? (storefront Phase 3)

Laravel's cart and list endpoints were public and believed a `user_id` written in the request body: anyone could read,
change or delete the cart of any user by sending that user's number (and `delete-cart-item/{id}` checked no owner at
all). The owner here is only ever:

- the signed-in shopper (the bearer token), whatever `user_id` the body says; or
- a guest, named by the browser's `unique_id` (a UUID the browser invented, as before). Whoever knows it owns that
  guest cart, exactly as in Laravel. It is checked to look like one, so arbitrary text never reaches a query.
"""

import zlib
from dataclasses import dataclass

from django.conf import settings
from django.db import connection
from django.db.models import QuerySet

from apps.accounts.models import User
from apps.common.storefront import value

from .guest_merge import is_guest_id
from .models import Cart, ShoppingList


@dataclass(frozen=True)
class Owner:
    user: User | None = None
    guest_id: str | None = None
    any_guest: bool = False  # legacy switch: a guest cart found by its number alone (see GUEST_CART_BY_NUMBER)

    @property
    def is_guest(self) -> bool:
        return self.user is None

    def carts(self) -> QuerySet:
        """The carts (one per product line) of this owner that were not deleted."""
        if self.user is not None:
            return Cart.objects.filter(user=self.user, is_deleted=False)
        if self.any_guest:
            return Cart.objects.filter(unique_id__isnull=False, user__isnull=True, is_deleted=False)
        return Cart.objects.filter(unique_id=self.guest_id, user__isnull=True, is_deleted=False)

    def lists(self) -> QuerySet:
        if self.user is not None:
            return ShoppingList.objects.filter(user=self.user, is_deleted=False)
        return ShoppingList.objects.filter(unique_id=self.guest_id, user__isnull=True, is_deleted=False)

    def lock(self) -> None:
        """Serialises this owner's writes for the rest of the transaction (two taps = one cart line, not two)."""
        if self.user is not None:
            User.objects.select_for_update().filter(pk=self.user.pk).first()
            return
        key = zlib.crc32(("cart:" + (self.guest_id or "*")).encode())
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def owner_of(view, request, *, by_cart_number: bool = False) -> Owner | None:
    """The signed-in shopper, else the guest named by `unique_id`, else None (nobody the request can speak for).

    `by_cart_number` is for the two calls the old Angular cart page makes without a guest id; it only has an effect
    when `GUEST_CART_BY_NUMBER` is switched on, and then only reaches guest carts."""
    shopper = view.shopper
    if shopper is not None:
        return Owner(user=shopper)
    guest_id = value(request, "unique_id")
    if is_guest_id(guest_id):
        return Owner(guest_id=guest_id)
    if by_cart_number and settings.GUEST_CART_BY_NUMBER and guest_id in (None, ""):
        return Owner(any_guest=True)
    return None
