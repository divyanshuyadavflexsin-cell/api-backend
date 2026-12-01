from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.catalog.category_selectors import children_of
from apps.common.api import country_id_from, fail, language_id_from, ok

from . import comparison, lookups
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


class SalesComparisonView(APIView):
    """POST vendor/sales-comparison {granularity, periods: [{from, to, filters}]}: sales of one or two periods."""

    policy = requires("Dashboard", "VIEW")

    def post(self, request):
        try:
            records = comparison.compare(
                request.user,
                country_id_from(request),
                granularity=request.data.get("granularity"),
                periods=request.data.get("periods"),
                language_id=language_id_from(request),
                split_by_vendor=request.data.get("split_by_vendor") is True,
            )
        except comparison.ComparisonError as error:
            return fail(str(error))
        return ok("Sales comparison retrieved successfully", records=records)


class VendorCustomersView(APIView):
    """POST admin/vendor/customers {vendor_ids?, keyword?}: the customers who bought from the user's products."""

    policy = requires("Dashboard", "VIEW")

    def post(self, request):
        records = lookups.vendor_customers(
            request.user,
            country_id_from(request),
            vendor_ids=request.data.get("vendor_ids"),
            keyword=str(request.data.get("keyword") or ""),
        )
        return ok(records=records)


class VendorProductsView(APIView):
    """GET vendor/products?vendor_ids=1,2&keyword=: the products to pick in the comparison."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        q = request.query_params
        records = lookups.vendor_products(
            request.user,
            country_id_from(request),
            language_id_from(request),
            vendor_ids=q.get("vendor_ids"),
            keyword=q.get("keyword", ""),
        )
        return ok(records=records)


class SubcategoriesView(APIView):
    """GET get-subcategories?category_id=: the categories directly under one; without an id, the top level."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        parent = request.query_params.get("category_id", "")
        if parent and not parent.isdigit():
            return ok(records=[])
        return ok(
            records=children_of(
                country_id=country_id_from(request),
                language_id=language_id_from(request),
                parent_id=int(parent) if parent else None,
            )
        )


class DistrictsView(APIView):
    """GET get-districts-by-country?country_id= (default: the selected country)."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        asked = request.query_params.get("country_id", "")
        return ok(records=lookups.districts_of(int(asked) if asked.isdigit() else country_id_from(request)))


class TownshipsView(APIView):
    """GET get-townships-by-district?district_id=."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        district = request.query_params.get("district_id", "")
        return ok(records=lookups.townships_of(int(district)) if district.isdigit() else [])


class DemographicOptionsView(APIView):
    """GET vendor/customer-age-gender: the age groups and genders the comparison can filter by."""

    policy = requires("Dashboard", "VIEW")

    def get(self, request):
        return ok(records=lookups.demographic_options(country_id_from(request)))
