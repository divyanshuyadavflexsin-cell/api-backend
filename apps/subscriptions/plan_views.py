from rest_framework.views import APIView

from apps.authn.policy import ADMIN_ONLY, PANEL_USER
from apps.common.api import fail, ok
from apps.payments.payment_gateway import GatewayError

from . import plan_services as services
from .plan_input import PlanInputError, parse_new_plan, parse_plan_update


class ActivePlansView(APIView):
    """GET admin/plans: the plans a vendor can choose from (the active ones)."""

    policy = PANEL_USER

    def get(self, request):
        try:
            return ok(data=services.list_plans(active_only=True))
        except GatewayError as error:
            return fail(str(error))


class AllPlansView(APIView):
    """GET admin/get-all-plans: every plan, active or not (the admin's list)."""

    policy = ADMIN_ONLY

    def get(self, request):
        try:
            return ok(data=services.list_plans(active_only=False))
        except GatewayError as error:
            return fail(str(error))


class AddPlanView(APIView):
    """POST admin/add-plan {nickname, amount, interval}."""

    policy = ADMIN_ONLY

    def post(self, request):
        try:
            plan = services.add_plan(**parse_new_plan(request.data))
        except (PlanInputError, GatewayError) as error:
            return fail(str(error))
        return ok("Added plan successfully.", data=plan)


class UpdatePlanView(APIView):
    """POST admin/update-plan {plan_id, nickname, active}: the name, and whether vendors can still choose it."""

    policy = ADMIN_ONLY

    def post(self, request):
        try:
            plan = services.update_plan(**parse_plan_update(request.data))
        except (PlanInputError, GatewayError) as error:
            return fail(str(error))
        return ok("Updated plan successfully.", data=plan)
