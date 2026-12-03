"""Order pages of the storefront (Phase 4). Signed-in shoppers only, and only their own orders."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, say
from apps.common.storefront import country_id, language_id, positive_int, value

from . import customer_orders as reads
from . import customer_services as writes
from . import invoice

PAGE_SIZES = 100


class _Mine(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"

    def language(self, request) -> str:
        return language_of(value(request, "language_code", "en"))

    def paging(self, request) -> tuple[int, int]:
        return (
            positive_int(value(request, "page"), 1, 100_000),
            positive_int(value(request, "items_per_page"), 10, PAGE_SIZES),
        )


class MyOrdersView(_Mine):
    """GET or POST my-orders {page, items_per_page, status, order_type, keywords, sort_by_date}"""

    def get(self, request):
        return self.respond(request)

    post = get

    def respond(self, request):
        page, per_page = self.paging(request)
        rows, total = reads.my_orders(
            request.user,
            language_id=language_id(request),
            page=page,
            per_page=per_page,
            status=str(value(request, "status") or "all"),
            order_type=str(value(request, "order_type") or "all"),
            keyword=value(request, "keywords"),
            days=positive_int(value(request, "sort_by_date"), 0, 3650),
        )
        return Response(
            {
                "status": True,
                "total_counts": total,
                "paginate": [{"items_per_page": per_page, "page": page}],
                "data": rows,
                "code": 200,
            }
        )


class MyMembershipOrdersView(_Mine):
    """GET my-membership-orders {page, items_per_page, status, keywords}"""

    def get(self, request):
        page, per_page = self.paging(request)
        rows, total = reads.my_membership_orders(
            request.user,
            language_id=language_id(request),
            page=page,
            per_page=per_page,
            status=str(value(request, "status") or "all"),
            keyword=value(request, "keywords"),
        )
        return Response(
            {
                "status": True,
                "total_counts": total,
                "paginate": [{"items_per_page": per_page, "page": page}],
                "data": rows,
                "code": 200,
            }
        )


class OrderDetailView(_Mine):
    """GET order/detail/<custom order id>"""

    def get(self, request, order_id: str):
        return Response(reads.order_detail(request.user, order_id, language_id=language_id(request)))


class InvoiceView(_Mine):
    """GET order/invoice/<custom order id>: a PDF of the shopper's own order; answers with its link."""

    def get(self, request, order_id: str):
        language = self.language(request)
        link = invoice.create(request.user, order_id, language=language, language_id=language_id(request))
        if link is None:
            return fail(say("No Order Found.", language))
        return Response(
            {
                "status": True,
                "invoice_url": link,
                "message": say("Invoice has been created successfully.", language),
                "code": 200,
            }
        )


class ReOrderProductsView(_Mine):
    """GET re-order/products {page, items_per_page}: what the shopper already received, to buy again."""

    def get(self, request):
        page, per_page = self.paging(request)
        rows, total = reads.reorder_products(
            request.user, country_id=country_id(request), language_id=language_id(request), page=page, per_page=per_page
        )
        return Response({"status": True, "total_counts": total, "data": rows, "code": 200})


class CancelOrderView(_Mine):
    """GET order/cancel/<order item id> (a GET that changes data: the Angular page calls it so)."""

    def get(self, request, item_id: str):
        language = self.language(request)
        try:
            writes.cancel_item(request.user, item_id)
        except writes.CustomerOrderError as error:
            return fail(say(str(error), language))
        return Response(
            {"status": True, "message": say("Order has been cancelled successfully.", language), "code": 200}
        )
