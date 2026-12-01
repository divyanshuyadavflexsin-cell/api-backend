"""Delivery address endpoints of the storefront. Signed-in shoppers only, each acting on their own addresses."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.shopper_input import InputError, parse_address
from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import body, country_id, language_id, value

from . import address_services as service


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class _Address(APIView):
    policy = AUTHENTICATED


class _AddressWrite(_Address):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "profile"


class AddressListView(_Address):
    """GET address/list"""

    def get(self, request):
        return Response({"status": True, "records": service.listing(request.user), "code": 200})


class AddressCreateView(_AddressWrite):
    """POST address/create"""

    def post(self, request):
        language = _lang(request)
        try:
            parsed = parse_address(body(request), language, updating=False, header_country=country_id(request))
            address = service.create(request.user, parsed, language_id(request))
        except (InputError, service.AddressError) as error:
            return fail(say(str(error), language))
        return Response(
            {
                "status": True,
                "message": say("Address has been created successfully.", language),
                "address_id": address.pk,
                "code": 200,
            }
        )


class AddressUpdateView(_AddressWrite):
    """POST address/update/{id}"""

    def post(self, request, address_id: int):
        language = _lang(request)
        try:
            parsed = parse_address(body(request), language, updating=True, header_country=country_id(request))
            service.update(request.user, address_id, parsed, language_id(request))
        except (InputError, service.AddressError) as error:
            return fail(say(str(error), language))
        return Response(
            {"status": True, "message": say("Address has been updated successfully.", language), "code": 200}
        )


class AddressDeleteView(_AddressWrite):
    """DELETE address/delete/{id}"""

    def delete(self, request, address_id: int):
        language = _lang(request)
        try:
            service.delete(request.user, address_id)
        except service.AddressError as error:
            return fail(say(str(error), language))
        return Response(
            {"status": True, "message": say("Address has been deleted successfully.", language), "code": 200}
        )


class AddressDefaultView(_AddressWrite):
    """POST address/create/default {address_id}"""

    def post(self, request):
        language = _lang(request)
        raw = body(request).get("address_id")
        if raw in (None, ""):
            return fail(required("address id", language))
        try:
            service.make_default(request.user, raw)
        except service.AddressError as error:
            return fail(say(str(error), language))
        return Response(
            {"status": True, "message": say("Address has been updated successfully.", language), "code": 200}
        )
