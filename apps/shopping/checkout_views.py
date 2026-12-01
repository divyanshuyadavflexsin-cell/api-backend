"""Checkout endpoints of the storefront (Phase 4): `checkout`, `payment_preview`, `apply_promo_code`.

All three need a signed-in shopper and price THEIR basket only. Laravel's `payment_preview` returned any address by id
(a stranger's name, phone and street); here an address that is not the shopper's is simply not found.
"""

from django.db import DatabaseError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, body, country_id, language_id, value
from apps.orders import pickup_services
from apps.orders.models import SelfPickup
from apps.payments import card_services
from apps.payments.payment_gateway import GatewayError

from . import cart_recurrence, promo_codes
from . import checkout_services as basket_of
from .cart_payload import php_round
from .guest_merge import merge_guest_shopping


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class _Checkout(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "checkout"

    def delivery(self, request) -> str:
        return basket_of.EXPRESS if str(value(request, "delivery_option") or "") == basket_of.EXPRESS else "free"

    def priced(self, request, delivery_option: str):
        return basket_of.price(
            request.user,
            offers=cart_recurrence.read(request),
            country_id=country_id(request),
            language_id=language_id(request),
            delivery_option=delivery_option,
            only_product=ascii_int(value(request, "product_id")),
        )


class CheckoutView(_Checkout):
    """POST checkout {unique_id?, product_id?, delivery_option?, is_recurring?, recurring_details?}"""

    def post(self, request):
        language = _lang(request)
        # a shopper who just signed in brings the cart they filled as a guest
        merge_guest_shopping(value(request, "unique_id"), request.user)
        try:
            basket = self.priced(request, self.delivery(request))
        except DatabaseError:
            return fail(say("Something went wrong", language))
        records = {
            "address": basket_of.addresses_of(request.user),
            "order_details": basket.details,
            "cart": basket.cart,
        }
        return Response({"status": True, "records": records, "code": 200})


class PaymentPreviewView(_Checkout):
    """POST payment_preview {address_id (not for self pickup), delivery_option?, product_id?, recurring...}"""

    def post(self, request):
        language, data = _lang(request), body(request)
        delivery_option = str(value(request, "delivery_option") or "free")
        self_pickup = delivery_option == "self_pickup"
        if not self_pickup and data.get("address_id") in (None, ""):
            return fail(required("address id", language))
        user = request.user
        try:
            cards = card_services.list_cards(user)
        except GatewayError as error:
            return fail(say(str(error), language))

        pickup_row = address = None
        if self_pickup:
            pickup_row = SelfPickup.objects.filter(user=user).order_by("id").first()
            wanted = ascii_int(data.get("address_id"))
            if wanted:
                pickup_row = SelfPickup.objects.filter(pk=wanted, user=user).first() or pickup_row
            address = pickup_services.record(pickup_row)
        else:
            owned = basket_of.own_address(user, data.get("address_id"))
            if owned is not None:
                address = next((a for a in basket_of.addresses_of(user) if a["id"] == owned.pk), None)

        basket = self.priced(request, self.delivery(request))
        details = basket.details
        return Response(
            {
                "status": True,
                "records": {"order_details": details, "cart": basket.cart},
                "delivery_option": pickup_services.record(pickup_row),
                "address": address,
                "payment_method": cards,
                "is_recurring": bool(details.get("is_recurring")),
                "recurring_details": details.get("recurring_details") or [],
                "code": 200,
            }
        )


class ApplyPromoView(_Checkout):
    """POST apply_promo_code {code, subtotal}: what the cart would cost with the code. It does NOT use the code up."""

    def post(self, request):
        language, data = _lang(request), body(request)
        for field in ("code", "subtotal"):
            if data.get(field) in (None, ""):
                return fail(required(field, language))
        if not isinstance(data.get("code"), (str, int)):
            return fail(say("Your promo code is invalid.", language))
        description = promo_codes.find(
            str(data["code"]), language_id=language_id(request), country_id=country_id(request)
        )
        if description is None:
            return fail(say("Your promo code is invalid.", language))
        try:
            coupon = promo_codes.check(description)
        except promo_codes.PromoError as error:
            return fail(say(str(error), language))

        basket = self.priced(request, "free")
        goods = basket.total
        off = promo_codes.amount_off(description, coupon, goods)
        after = php_round(goods - off)
        taxes = basket.totals["taxes"]
        estimated = php_round(after + taxes)
        details = basket.details
        calculation = {
            "theians_used": details["theians_used"],
            "items_quantity": basket.totals["quantity"],
            "sub_total": basket.totals["subtotal"],
            "discountType": basket.totals["discount_type"],
            "discounts": basket.totals["discounts"],
            "promo_code_discount": off,
            "total": after,
            "delivery": "free",
            "tax_value": php_round(taxes),
            "estimated_taxes": taxes,
            "estimated_total": estimated,
        }
        return Response(
            {
                "status": True,
                "payment_calculation": calculation,
                "data": {
                    "estimated_tax": calculation["tax_value"],
                    "discount": calculation["discounts"],
                    "subtotal": calculation["sub_total"],
                    "total": after,
                },
                "subtotal": data["subtotal"],
                "message": say("Promo code has been applied successfully.", language),
                "code": 200,
            }
        )
