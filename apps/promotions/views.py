from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import selectors, services


class PromoCodeListView(APIView):
    """GET promo-codes: the promo codes the user may see. POST: create one."""

    policy = {"GET": requires("Promo Code", "VIEW"), "POST": requires("Promo Code", "ADD")}

    def get(self, request):
        records, total = selectors.list_promo_codes(
            user=request.user, params=ListParams.from_request(request), language_id=language_id_from(request)
        )
        return list_response(records, total)

    def post(self, request):
        try:
            promo = services.create_promo_code(
                user=request.user,
                country_id=country_id_from(request),
                language_id=language_id_from(request),
                data=request.data,
            )
        except services.PromoError as error:
            return fail(str(error))
        record = selectors.get_promo_code(user=request.user, promo_id=promo.pk, language_id=language_id_from(request))
        return Response({"status": True, "message": "Promo code created successfully.", "data": record, "code": 201})


class PromoCodeDetailView(APIView):
    policy = {
        "GET": requires("Promo Code", "VIEW", ("Promo Code", "EDIT")),
        "PUT": requires("Promo Code", "EDIT"),
        "DELETE": requires("Promo Code", "DELETE"),
    }

    def get(self, request, promo_id: int):
        record = selectors.get_promo_code(user=request.user, promo_id=promo_id, language_id=language_id_from(request))
        if record is None:
            return fail(services.NOT_FOUND)
        return ok("Promo code fetched successfully.", data=record)

    def put(self, request, promo_id: int):
        try:
            promo = services.update_promo_code(user=request.user, promo_id=promo_id, data=request.data)
        except services.PromoError as error:
            return fail(str(error))
        if promo is None:
            return fail(services.NOT_FOUND)
        record = selectors.get_promo_code(user=request.user, promo_id=promo.pk, language_id=language_id_from(request))
        return ok("Promo code updated successfully.", data=record)

    def delete(self, request, promo_id: int):
        if not services.delete_promo_code(user=request.user, promo_id=promo_id):
            return fail(services.NOT_FOUND)
        return ok("Promo code deleted successfully.")


class RecurrenceListView(APIView):
    """GET recurrences: how often a promo code repeats (the choices of its form)."""

    policy = requires("Promo Code", "ADD", ("Promo Code", "EDIT"), ("Promo Code", "VIEW"))

    def get(self, request):
        return ok(data=selectors.recurrence_options())
