from django.conf import settings
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import card_services as services
from . import payment_history as history
from .payment_gateway import GatewayError


class CardListView(APIView):
    """GET get/payment_method: the signed-in user's saved cards."""

    policy = requires("Payment Methods", "VIEW")

    def get(self, request):
        try:
            return ok(data=services.list_cards(request.user))
        except GatewayError as error:
            return fail(str(error))


class CardSetupView(APIView):
    """GET payment/setup_intent: the client secret the browser uses to save a card with Stripe."""

    policy = requires("Payment Methods", "ADD")

    def get(self, request):
        try:
            secret = services.start_card_setup(request.user)
            return ok("Created successfully!!", client_secret=secret, publishable_key=settings.STRIPE_PUBLISHABLE_KEY)
        except GatewayError as error:
            return fail(str(error))


class CardRemoveView(APIView):
    """POST payment_method/remove {payment_method}: removes one of the user's own cards."""

    policy = requires("Payment Methods", "DELETE", ("Payment Methods", "VIEW"))

    def post(self, request):
        try:
            services.remove_card(request.user, request.data.get("payment_method"))
        except GatewayError as error:
            return fail(str(error))
        return ok("Payment method removed successfully.")


class PaymentHistoryView(APIView):
    """GET admin/payment-history?page&per_page[&user_id]: the invoices of the user's membership. Only an admin or
    sub admin may name another user (a vendor of the country)."""

    policy = requires("Subscriptions", "VIEW")

    def get(self, request):
        params = ListParams.from_request(request)
        try:
            result = history.payment_history(
                request.user,
                country_id_from(request),
                request.query_params.get("user_id"),
                page=params.page,
                per_page=params.per_page,
            )
        except (history.HistoryError, GatewayError) as error:
            return fail(str(error))
        return list_response(result["records"], result["total"])
