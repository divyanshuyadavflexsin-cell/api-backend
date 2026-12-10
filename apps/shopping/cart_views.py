"""Cart endpoints of the storefront (Phase 3). Used by guests and signed-in shoppers alike, so they are public: the
owner is the bearer token when there is one, else the guest's `unique_id` (see `identity`)."""

from rest_framework.response import Response

from apps.common.api import fail, ok
from apps.common.messages import language_of, required, say
from apps.common.storefront import (
    PublicStorefrontView,
    ascii_int,
    body,
    country_id,
    language_id,
    location,
    value,
)

from . import cart_payload, cart_recurrence, list_services
from . import cart_services as service
from .identity import Owner, owner_of

NO_OWNER_READ = "The user id field is required when unique id is not present."
NO_OWNER_WRITE = "The unique id field is required."


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class _Cart(PublicStorefrontView):
    by_cart_number = False  # the two calls the old Angular page makes for a guest without `unique_id`

    def owner(self, request) -> Owner | None:
        return owner_of(self, request, by_cart_number=self.by_cart_number)


def _truthy(raw) -> bool:
    return raw is True or (isinstance(raw, str) and raw.strip().lower() in {"1", "true", "yes", "on"}) or raw == 1


class SaveCartView(_Cart):
    """POST save-cart {product_id, quantity, price, product_variants?, selected_attribute?, has_any_recurrence?,
    unique_id?}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        product_id = ascii_int(data.get("product_id"))
        if data.get("product_id") in (None, ""):
            return fail(required("product id", language))
        if product_id is None:
            return fail(say("The selected product id is invalid.", language))
        for field in ("quantity", "price"):
            if data.get(field) in (None, ""):
                return fail(required(field, language))
        owner = self.owner(request)
        if owner is None:
            return fail(say("unique id field is required", language))
        quantity = ascii_int(data.get("quantity"))
        variant_raw = data.get("product_variants")
        variant_id = ascii_int(variant_raw) if variant_raw not in (None, "", 0, "0") else None
        if variant_raw not in (None, "", 0, "0") and variant_id is None:
            return fail(say("The selected product variants is invalid.", language))
        try:
            record = service.add_item(
                owner,
                product_id=product_id,
                quantity=quantity if quantity is not None else 0,
                variant_id=variant_id,
                selected=data.get("selected_attribute"),
                recurrence_flag=_truthy(data.get("has_any_recurrence")) if "has_any_recurrence" in data else None,
            )
        except service.CartError as error:
            return fail(say(str(error), language))
        list_services.sync_guest_product(
            owner, product_id, country_id=country_id(request), language_id=language_id(request)
        )
        return Response({"status": True, "records": record, "is_update": False, "code": 200})


class GetCartView(_Cart):
    """POST get-cart {unique_id?, lat?, lng?, is_recurrence?, recurrence_details?}"""

    saved = False

    def post(self, request):
        language = _lang(request)
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_READ, language))
        lat, lng = location(request)
        saved = self.saved or cart_recurrence.wants_saved(request)
        records, details = cart_payload.build(
            owner,
            saved=saved,
            offers=cart_recurrence.read(request),
            country_id=country_id(request),
            language_id=language_id(request),
            lat=lat,
            lng=lng,
        )
        return Response({"status": True, "records": records, "order_detials": details, "code": 200})


class GetSaveForLaterView(GetCartView):
    """POST get-save-for-later: the same answer as get-cart, for the "saved for later" shelf."""

    saved = True


class UpdateCartQuantityView(_Cart):
    """POST update-cart-quantity {cart_item_id (the CART id), quantity}"""

    by_cart_number = True

    def post(self, request):
        data, language = body(request), _lang(request)
        for field, label in (("cart_item_id", "cart item id"), ("quantity", "quantity")):
            if data.get(field) in (None, ""):
                return fail(required(label, language))
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_WRITE, language))
        cart_id, quantity = ascii_int(data.get("cart_item_id")), ascii_int(data.get("quantity"))
        try:
            if cart_id is None:
                raise service.CartError("Cart item not found.")
            service.set_quantity(owner, cart_id, quantity if quantity is not None else 0)
        except service.CartError as error:
            return fail(say(str(error), language))
        return ok(say("Quantity has updated successfully.", language))


class UpdateCartItemView(_Cart):
    """POST update-cart-item {cart_item_id (the cart ITEM id), checkout}"""

    def post(self, request):
        data, language = body(request), _lang(request)
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_WRITE, language))
        item_id = ascii_int(data.get("cart_item_id"))
        ticked = data.get("checkout") is True or (isinstance(data.get("checkout"), str) and data["checkout"] == "true")
        try:
            if item_id is None:
                raise service.CartError("Cart item not found.")
            service.set_checkout(owner, item_id, ticked)
        except service.CartError as error:
            return fail(say(str(error), language))
        return ok(say("Cart item has been updated successfully.", language))


class DeleteCartItemView(_Cart):
    """DELETE delete-cart-item/{cart id}: the line goes with its cart."""

    by_cart_number = True

    def delete(self, request, cart_id: int):
        language = _lang(request)
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_WRITE, language))
        try:
            service.remove(owner, cart_id)
        except service.CartError as error:
            return fail(say(str(error), language))
        return ok(say("Cart item has been deleted successfully.", language))


class CartCountView(_Cart):
    """POST get-total-cart-count {unique_id?}: the number on the cart icon."""

    def post(self, request):
        language = _lang(request)
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_WRITE, language))
        return Response({"status": True, "count": service.count(owner, country_id(request)), "code": 200})


class _Move(_Cart):
    to_saved = True
    done = ""

    def post(self, request):
        data, language = body(request), _lang(request)
        if data.get("cart_id") in (None, ""):
            return fail(required("cart id", language))
        owner = self.owner(request)
        if owner is None:
            return fail(say(NO_OWNER_READ, language))
        cart_id = ascii_int(data.get("cart_id"))
        try:
            if cart_id is None:
                raise service.CartError("Cart item not found.")
            record = service.move(owner, cart_id, to_saved=self.to_saved)
        except service.CartError as error:
            return fail(say(str(error), language))
        return ok(say(self.done, language), records=record)


class MoveToSaveForLaterView(_Move):
    """POST move-to-save-for-later {cart_id}"""

    to_saved, done = True, "Product moved to save for later."


class MoveSaveForLaterToCartView(_Move):
    """POST move-save-for-later-to-cart {cart_id}"""

    to_saved, done = False, "Product moved to cart."
