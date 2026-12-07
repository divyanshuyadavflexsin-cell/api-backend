from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, ok
from apps.payments.payment_gateway import GatewayError

from . import membership_services as services


def _failed(error: GatewayError):
    return fail(str(error))


class SubscriptionListView(APIView):
    """GET admin/subscription-list: a vendor's own subscriptions (their staff see their vendor's); an admin sees the
    country's vendors'."""

    policy = requires("Subscriptions", "VIEW")

    def get(self, request):
        params = ListParams.from_request(request)
        try:
            found = services.list_subscriptions(request.user, country_id_from(request), params)
        except GatewayError as error:
            return _failed(error)
        return ok(
            records=found["records"],
            paginate=[{"total_records": found["total"], "current_page_records": len(found["records"])}],
            active_subscription=found["active"],
        )


class CurrentSubscriptionView(APIView):
    """GET admin/current-subscription: the membership in force and the plan change planned for its end."""

    policy = requires("Subscriptions", "VIEW")

    def get(self, request):
        try:
            found = services.current(request.user)
        except GatewayError as error:
            return _failed(error)
        if found["data"] is None:
            return ok("No active subscription found.", data=None)
        owner = found["owner"]
        return ok(
            data=found["data"],
            subscription_status=owner.subscription_status,
            on_trial=owner.on_trial,
            subscription_start_at=owner.subscription_start_at,
            subscription_end_at=owner.subscription_end_at,
            pending_plan=found["pending_plan"],
        )


class UpcomingPlanView(APIView):
    """GET admin/upcoming-plan: the plan that takes over when the paid period ends."""

    policy = requires("Subscriptions", "VIEW")

    def get(self, request):
        try:
            data = services.upcoming(request.user)
        except GatewayError as error:
            return _failed(error)
        return ok(None if data else "No upcoming plan found.", data=data)


class SubscriptionPreviewView(APIView):
    """GET admin/subscription-preview?plan_id=: what choosing the plan would do and cost."""

    policy = requires("Subscriptions", "VIEW")

    def get(self, request):
        try:
            data = services.preview(request.user, str(request.query_params.get("plan_id", "")).strip())
        except GatewayError as error:
            return _failed(error)
        return ok(data=data)


class SubscribeView(APIView):
    """POST admin/subscription {plan_id, payment_method}: start a membership, or change the one the vendor has."""

    policy = requires("Subscriptions", "ADD")

    def post(self, request):
        try:
            message = services.subscribe(request.user, request.data.get("plan_id"), request.data.get("payment_method"))
        except GatewayError as error:
            return _failed(error)
        return ok(message)


class UpdateSubscriptionView(APIView):
    """POST admin/update-subscription {subscription_id, plan_id, payment_method?}: change the plan of the membership."""

    policy = requires("Subscriptions", "EDIT")

    def post(self, request):
        data = request.data
        try:
            current = services.current(request.user)["data"]
            if not current or current["stripe_subscription_id"] != str(data.get("subscription_id") or ""):
                raise services.MembershipError("Subscription not found.")
            message = services.subscribe(
                request.user, data.get("plan_id"), data.get("payment_method") or current["payment_method"]
            )
        except GatewayError as error:
            return _failed(error)
        return ok(message)


class CancelSubscriptionView(APIView):
    """POST admin/cancel-subscription {subscription_id}: end the vendor's own membership."""

    policy = requires("Subscriptions", "DELETE")

    def post(self, request):
        try:
            message = services.cancel(request.user, request.data.get("subscription_id"))
        except GatewayError as error:
            return _failed(error)
        return ok(message)


class CancelPlannedChangeView(APIView):
    """POST admin/cancel-planned-plan-change: keep the current plan after all."""

    policy = requires("Subscriptions", "EDIT")

    def post(self, request):
        try:
            message = services.cancel_pending_change(request.user)
        except GatewayError as error:
            return _failed(error)
        return ok(message)
