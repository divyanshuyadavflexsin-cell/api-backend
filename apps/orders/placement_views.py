"""`payment/place_order` (storefront Phase 4): the call that charges the card."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, body, clean_text, country_id, language_id, value
from apps.payments.payment_gateway import GatewayError
from apps.shopping import cart_recurrence

from . import placement


def _truthy(raw) -> bool:
    return raw is True or raw == 1 or (isinstance(raw, str) and raw.strip().lower() in {"1", "true", "yes", "on"})


def _text(raw, limit: int) -> str:
    if isinstance(raw, dict):
        raw = raw.get("id") or raw.get("payment_method")
    if raw is None or isinstance(raw, (list, bool)):
        return ""
    return clean_text(str(raw)).strip()[: limit + 1]


class PlaceOrderView(APIView):
    """POST payment/place_order {payment_method, address_id, is_self_pickup, delivery_option, promo_code,
    payment_intent_id (the second step of a bank check), save_card, name, product_id, recurring_details...}"""

    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "order"

    def post(self, request):
        language, data = language_of(value(request, "language_code", "en")), body(request)
        card = _text(data.get("payment_method", data.get("payment_method_id")), 255)
        if not card:
            return fail(required("payment method", language))
        if len(card) > 255 or not card.isascii() or any(c.isspace() for c in card):
            return fail(say(placement.EXPIRED_CARD, language))
        intent_id = _text(data.get("payment_intent_id"), 255) or None
        if intent_id and (len(intent_id) > 255 or not intent_id.isascii() or any(c.isspace() for c in intent_id)):
            return fail(say("Invalid PaymentIntent status", language))
        delivery_option = str(value(request, "delivery_option") or "free")
        promo = _text(data.get("promo_code"), 100) or None
        try:
            outcome = placement.place_order(
                request.user,
                payment_method=card,
                payment_intent_id=intent_id,
                address_id=data.get("address_id"),
                self_pickup=_truthy(data.get("is_self_pickup")) or delivery_option == "self_pickup",
                delivery_option=delivery_option,
                promo_code=promo if promo and len(promo) <= 100 else None,
                save_card=_truthy(data.get("save_card")),
                card_name=_text(data.get("name"), 255) or None,
                offers=cart_recurrence.read(request),
                only_product=ascii_int(value(request, "product_id")),
                country_id=country_id(request),
                language_id=language_id(request),
                language=language,
            )
        except (placement.PlacementError, GatewayError) as error:
            return fail(say(str(error), language))
        if outcome.requires_action:
            return Response(
                {
                    "status": True,
                    "cart_items_count": outcome.cart_count,
                    "message": say("Please confirm the authentication!!", language),
                    "requires_action": True,
                    "payment_intent_client_secret": outcome.client_secret,
                    "code": 200,
                }
            )
        order = outcome.order
        return Response(
            {
                "status": True,
                "cart_items_count": outcome.cart_count,
                "message": say("Payment has been completed successfully!!", language),
                "is_recurring": outcome.is_recurring,
                "recurring_details": outcome.recurring or [],
                "payment_method": outcome.card_id,
                "order_id": order.pk,
                "custom_order_id": order.custom_order_id,
                "is_self_pickup": order.is_self_pickup == 1,
                "pickup_otp": order.pickup_otp,
                "code": 200,
            }
        )
