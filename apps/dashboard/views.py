from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import country_id_from, fail, ok

from . import dashboard_selectors as dashboard
from . import sales_trend as trend


class DashboardView(APIView):
    """GET dashboard: the totals on the first screen."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        return ok("Welcome to Dashboard", records=dashboard.summary(request.user, country_id_from(request)))


class SalesCancellationView(APIView):
    """GET sales-cancellation-report?start_date&end_date&vendor_id&store_id: sales and cancellations over time."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        q = request.query_params
        try:
            records = trend.sales_cancellation_report(
                request.user,
                country_id_from(request),
                start=q.get("start_date"),
                end=q.get("end_date"),
                vendor_id=q.get("vendor_id"),
                store_id=q.get("store_id"),
            )
        except trend.TrendError as error:
            return fail(str(error))
        return ok("Sales and cancellation report retrieved successfully", records=records)


class VendorListView(APIView):
    """GET vendor/list-by-country: the vendors of the country (admin and sub admin)."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        return ok(records=trend.vendors_for_filter(request.user, country_id_from(request)))
