"""Membership (recurring order) endpoints of the storefront (Phase 5). Signed-in shoppers, their own items only."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, body, value
from apps.payments.payment_gateway import GatewayError

from . import membership_services as service


class _Membership(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"

    def language(self, request) -> str:
        return language_of(value(request, "language_code", "en"))

    def integer(self, request, field: str) -> tuple[int | None, str | None]:
        """(number, error message) of a required whole-number field of the body."""
        language, raw = self.language(request), body(request).get(field)
        if raw in (None, ""):
            return None, required(field.replace("_", " "), language)
        number = ascii_int(raw)
        if number is None:
            return None, say(f"The {field.replace('_', ' ')} must be an integer.", language)
        return number, None

    def refuse(self, request, error: Exception) -> Response:
        message = str(error) if isinstance(error, service.MembershipError | GatewayError) else "Something went wrong"
        return fail(say(message, self.language(request)))


class SkipNextView(_Membership):
    """POST recurring-order/skip-next {order_item_id}"""

    def post(self, request):
        item_id, problem = self.integer(request, "order_item_id")
        if problem:
            return fail(problem)
        try:
            new_date = service.skip_next(request.user, item_id)
        except (service.MembershipError, GatewayError) as error:
            return self.refuse(request, error)
        return Response(
            {
                "status": True,
                "message": say("Next order skipped successfully.", self.language(request)),
                "data": {"order_item_id": item_id, "next_billing_date": new_date.strftime("%Y-%m-%d %H:%M:%S")},
                "code": 200,
            }
        )


class CancelView(_Membership):
    """POST recurring-order/cancel {order_item_id}"""

    def post(self, request):
        item_id, problem = self.integer(request, "order_item_id")
        if problem:
            return fail(problem)
        try:
            service.cancel(request.user, item_id)
        except (service.MembershipError, GatewayError) as error:
            return self.refuse(request, error)
        return Response(
            {
                "status": True,
                "message": say("Recurring order cancelled successfully.", self.language(request)),
                "data": {"order_item_id": item_id, "subscription_status": "cancelled"},
                "code": 200,
            }
        )


class UpdateMembershipView(_Membership):
    """POST update-membership-subscription {order_item_id, recurrence_id, payment_method | payment_method_id,
    quantity?}"""

    def post(self, request):
        language, data = self.language(request), body(request)
        item_id, problem = self.integer(request, "order_item_id")
        if problem:
            return fail(problem)
        recurrence_id, problem = self.integer(request, "recurrence_id")
        if problem:
            return fail(problem)
        method = data.get("payment_method") or data.get("payment_method_id")
        if not isinstance(method, str) or not method.strip():
            return fail(required("payment method", language))
        quantity = None
        if data.get("quantity") not in (None, ""):
            quantity = ascii_int(data.get("quantity"))
            if not quantity:
                return fail(say("The quantity must be at least 1.", language))
        try:
            service.change(
                request.user,
                item_id,
                recurrence_id=recurrence_id,
                payment_method=method.strip()[:255],
                quantity=quantity,
            )
        except (service.MembershipError, GatewayError) as error:
            return self.refuse(request, error)
        return Response(
            {
                "status": True,
                "message": say("Membership subscription updated successfully.", language),
                "code": 200,
            }
        )
