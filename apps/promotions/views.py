from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import recurrences, recurring_selectors, recurring_services, selectors, services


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


class RecurringPromoListView(APIView):
    """GET recurring-promos: the recurring promos the user may see. POST: create one."""

    policy = {"GET": requires("Promo Code", "VIEW"), "POST": requires("Promo Code", "ADD")}

    def get(self, request):
        records, total = recurring_selectors.list_recurring_promos(
            user=request.user, params=ListParams.from_request(request), language_id=language_id_from(request)
        )
        return list_response(records, total)

    def post(self, request):
        try:
            promo = recurring_services.create_recurring_promo(user=request.user, data=request.data)
        except services.PromoError as error:
            return fail(str(error))
        record = recurring_selectors.get_recurring_promo(
            user=request.user, promo_id=promo.pk, language_id=language_id_from(request)
        )
        return Response(
            {"status": True, "message": "Recurring promo created successfully", "data": record, "code": 201}
        )


class RecurringPromoDetailView(APIView):
    policy = {
        "GET": requires("Promo Code", "VIEW", ("Promo Code", "EDIT")),
        "PUT": requires("Promo Code", "EDIT"),
        "DELETE": requires("Promo Code", "DELETE"),
    }

    def get(self, request, promo_id: int):
        record = recurring_selectors.get_recurring_promo(
            user=request.user, promo_id=promo_id, language_id=language_id_from(request)
        )
        if record is None:
            return fail(recurring_services.NOT_FOUND)
        return ok("Recurring promo fetched successfully", data=record)

    def put(self, request, promo_id: int):
        try:
            promo = recurring_services.update_recurring_promo(user=request.user, promo_id=promo_id, data=request.data)
        except services.PromoError as error:
            return fail(str(error))
        if promo is None:
            return fail(recurring_services.NOT_FOUND)
        record = recurring_selectors.get_recurring_promo(
            user=request.user, promo_id=promo.pk, language_id=language_id_from(request)
        )
        return ok("Recurring promo updated successfully", data=record)

    def delete(self, request, promo_id: int):
        if not recurring_services.delete_recurring_promo(user=request.user, promo_id=promo_id):
            return fail(recurring_services.NOT_FOUND)
        return ok("Recurring promo deleted successfully")


class RecurrenceListView(APIView):
    """GET recurrences: how often a promo repeats (the choices of the promo forms, and the admin's Recurrence page).
    POST: add one. Adding, changing and deleting are for admins only: no role can hold the "Recurrence" module, so
    only an admin passes."""

    policy = {
        "GET": requires("Promo Code", "ADD", ("Promo Code", "EDIT"), ("Promo Code", "VIEW"), ("Recurrence", "VIEW")),
        "POST": requires("Recurrence", "ADD"),
    }

    def get(self, request):
        records, total = recurrences.list_recurrences(
            # The forms ask for everything (is_limit=0) and want it oldest first; the page lists newest first.
            ListParams.from_request(request, default_desc=request.query_params.get("is_limit") != "0")
        )
        return Response(
            {
                "status": True,
                "records": records,
                "data": records,
                "paginate": [{"total_records": total, "current_page_records": len(records)}],
                "code": 200,
            }
        )

    def post(self, request):
        try:
            record = recurrences.create_recurrence(request.data)
        except services.PromoError as error:
            return fail(str(error))
        return ok("Recurrence created successfully", data=record)


class RecurrenceDetailView(APIView):
    policy = {"PUT": requires("Recurrence", "EDIT"), "DELETE": requires("Recurrence", "DELETE")}

    def put(self, request, recurrence_id: int):
        try:
            record = recurrences.update_recurrence(recurrence_id, request.data)
        except services.PromoError as error:
            return fail(str(error))
        if record is None:
            return fail(recurrences.NOT_FOUND)
        return ok("Recurrence updated successfully", data=record)

    def delete(self, request, recurrence_id: int):
        try:
            deleted = recurrences.delete_recurrence(recurrence_id)
        except services.PromoError as error:
            return fail(str(error))
        if deleted is None:
            return fail(recurrences.NOT_FOUND)
        return ok("Recurrence deleted successfully")
