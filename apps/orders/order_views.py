from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import order_selectors as selectors
from . import order_services as services


class OrderListView(APIView):
    """GET admin/orders/list: the order items the user may see (page, per_page, keyword, status, store_id, days)."""

    policy = requires("Order Management", "VIEW")

    def get(self, request):
        q = request.query_params
        records, total = selectors.list_order_items(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request),
            status=q.get("status", ""),
            store_id=int(q["store_id"]) if q.get("store_id", "").isdigit() else None,
            days=int(q["days"]) if q.get("days", "").isdigit() else 0,
        )
        return list_response(records, total)


class OrderDetailView(APIView):
    """GET admin/order-detail/<custom_order_id>."""

    policy = requires("Order Management", "VIEW")

    def get(self, request, custom_order_id: str):
        detail = selectors.order_detail(
            user=request.user, country_id=country_id_from(request), custom_order_id=custom_order_id
        )
        if detail is None:
            return fail("Order not found", code=404, http_status=404)
        return ok(**detail)


class OrderStatusView(APIView):
    """POST order/change_status {order_item_id, status}, or {order_item_id, pickup_expiry_date} (Unix time)."""

    policy = requires("Order Management", "EDIT")

    def post(self, request):
        if request.data.get("pickup_expiry_date"):  # Laravel: this field alone only stores the expiry time
            try:
                services.set_pickup_expiry(
                    actor=request.user,
                    country_id=country_id_from(request),
                    item_id=request.data.get("order_item_id"),
                    timestamp=request.data.get("pickup_expiry_date"),
                )
            except services.OrderError as error:
                return fail(str(error))
            return ok("Pickup Expiry date added successfully")
        try:
            services.change_status(
                actor=request.user,
                country_id=country_id_from(request),
                item_id=request.data.get("order_item_id"),
                status=request.data.get("status"),
                language=str(request.data.get("language_code") or "en"),
            )
        except services.OrderError as error:
            return fail(str(error))
        return ok("Status has been updated successfully.")


class PickupVerifyView(APIView):
    """POST self-pickup/verify-otp {otp, order_id}: the customer's code at the counter; marks the order delivered."""

    policy = requires("Order Management", "EDIT")

    def post(self, request):
        try:
            result = services.verify_pickup_code(
                actor=request.user,
                country_id=country_id_from(request),
                custom_order_id=request.data.get("order_id"),
                code=request.data.get("otp"),
            )
        except services.OrderError as error:
            return fail(str(error))
        return ok("OTP verified. Order marked as delivered.", data=result)
