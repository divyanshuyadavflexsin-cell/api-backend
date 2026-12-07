from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED, PANEL_USER_TYPES, can, requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok
from apps.common.messages import language_of, say
from apps.common.storefront import value

from . import card_input as parse
from . import card_services as services
from . import payment_history as history
from .payment_gateway import GatewayError

CARD_MODULES = ("Payment Methods", "Subscriptions")


def _lang(request) -> str:
    return language_of(value(request, "language_code", "en"))


class _Cards(APIView):
    """A signed-in shopper's own cards, or a panel user's (who also needs the role permission for the action).

    Laravel let any signed-in account use these (the card always comes from the account's own Stripe customer, never
    from the request), and the storefront's checkout depends on it: a customer has no role, so a role permission alone
    would lock every shopper out of their cards."""

    policy = AUTHENTICATED
    module_action = "VIEW"
    also_view = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        user = request.user
        if user.user_type in PANEL_USER_TYPES:
            needed = [self.module_action] + (["VIEW"] if self.also_view else [])
            # Choosing a plan needs the cards too, so a role that may use Subscriptions can use them for that
            if not any(all(can(user, module, action) for action in needed) for module in CARD_MODULES):
                raise PermissionDenied


class CardListView(_Cards):
    """GET get/payment_method: the signed-in user's saved cards."""

    def get(self, request):
        try:
            return ok(data=services.list_cards(request.user))
        except GatewayError as error:
            return fail(say(str(error), _lang(request)))


class CardSetupView(_Cards):
    """GET payment/setup_intent: the client secret the browser uses to save a card with Stripe."""

    module_action = "ADD"

    def get(self, request):
        language = _lang(request)
        try:
            secret = services.start_card_setup(request.user)
            return ok(
                say("Created successfully!!", language),
                client_secret=secret,
                publishable_key=settings.STRIPE_PUBLISHABLE_KEY,
            )
        except GatewayError as error:
            return fail(say(str(error), language))


class CardRemoveView(_Cards):
    """POST payment_method/remove {payment_method}: removes one of the user's own cards."""

    module_action = "DELETE"
    also_view = True

    def post(self, request):
        language = _lang(request)
        try:
            services.remove_card(request.user, request.data.get("payment_method"))
        except GatewayError as error:
            return fail(say(str(error), language))
        return ok(say("Payment method removed successfully.", language))


class CardUpdateView(_Cards):
    """POST payment_method/update {payment_method, billing?, exp_month + exp_year?, set_default?, subscription_id?}"""

    module_action = "EDIT"
    also_view = True

    def post(self, request):
        language = _lang(request)
        try:
            data = parse.parse_update(request, language)
            card = services.update_card(request.user, **data)
        except parse.InputError as error:
            return fail(str(error))
        except GatewayError as error:
            return fail(say(str(error), language))
        return ok(say("Payment method updated successfully.", language), data=card)


class CardDefaultView(_Cards):
    """POST make-default-payment-method {payment_method_id | payment_method}"""

    module_action = "EDIT"
    also_view = True

    def post(self, request):
        language = _lang(request)
        try:
            services.make_default(request.user, parse.parse_default(request, language))
        except parse.InputError as error:
            return fail(str(error))
        except GatewayError as error:
            return fail(say(str(error), language))
        return ok(say("Your default payment method updated successfully", language))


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
