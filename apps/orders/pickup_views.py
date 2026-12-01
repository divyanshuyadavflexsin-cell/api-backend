from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.people import PersonError
from apps.accounts.shopper_input import InputError, parse_self_pickup
from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, say
from apps.common.storefront import body, country_id, language_id, value

from . import pickup_services as service


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class SelfPickupSaveView(APIView):
    """POST add/self_pickup-address: saves the shopper's pickup person (one record per shopper)."""

    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "profile"

    def post(self, request):
        language = _lang(request)
        try:
            parsed = parse_self_pickup(body(request), language)
        except InputError as error:
            return fail(say(str(error), language))
        try:
            pickup = service.save(
                request.user, parsed, language_id=language_id(request), country_id=country_id(request)
            )
        except PersonError as error:
            return fail(say(str(error), language))
        return Response(
            {
                "status": True,
                "message": say("Self Pickup Address has been created successfully.", language),
                "address_id": pickup.pk,
                "code": 200,
            }
        )


class SelfPickupGetView(APIView):
    """GET get/self_pickup-address: the shopper's own pickup person, or null."""

    policy = AUTHENTICATED

    def get(self, request):
        return Response(
            {"status": True, "self_pickup_address": service.record(service.mine(request.user)), "code": 200}
        )
