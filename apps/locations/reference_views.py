from rest_framework.views import APIView

from apps.authn.policy import PUBLIC
from apps.common.api import ok
from apps.common.messages import language_of
from apps.common.storefront import body, value

from . import panama
from . import reference_selectors as selectors


class CountryListView(APIView):
    """GET country/list and country/list-all. Needed before sign-in too (vendor sign-up), so it is public."""

    policy = PUBLIC

    def get(self, request):
        default_only = request.query_params.get("type") == "default" and "list-all" not in request.path
        return ok(
            records=selectors.countries(default_only=default_only, keyword=request.query_params.get("keyword", ""))
        )


class StateListView(APIView):
    """GET state_by_country/list?country_id= (default 1)."""

    policy = PUBLIC

    def get(self, request):
        country = request.query_params.get("country_id", "")
        return ok(
            records=selectors.states_of(
                int(country) if country.isdigit() else 1, keyword=request.query_params.get("keyword", "")
            )
        )


class AccountTypeListView(APIView):
    """GET or POST account/type/list (country_id, default 1). Laravel took a POST; both work."""

    policy = PUBLIC

    def _answer(self, request):
        country = str(request.query_params.get("country_id") or body(request).get("country_id") or "")
        language = language_of(value(request, "language_code", "en"))
        return ok(records=selectors.account_types(int(country) if country.isdigit() else 1, language))

    get = post = _answer


class BankListView(APIView):
    """GET or POST bank/list. Country: `country_id`, else the `country-id` header, else 1 (Laravel took a POST)."""

    policy = PUBLIC

    def _answer(self, request):
        country = (
            request.query_params.get("country_id")
            or request.data.get("country_id")
            or request.headers.get("country-id")
        )
        country = str(country or "")
        return ok(records=selectors.banks_of(int(country) if country.isdigit() else 1))

    get = post = _answer


class PanamaProvinceView(APIView):
    """GET panama_province: the provinces of Panama with their districts (address forms, before sign-in too)."""

    policy = PUBLIC

    def get(self, request):
        return ok("Get record successfully", records=panama.provinces())
