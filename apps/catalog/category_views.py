from rest_framework.views import APIView

from apps.authn.policy import PUBLIC, requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import category_selectors as selectors
from . import category_services as services
from .category_input import parse_category_input


class CategoryListView(APIView):
    """GET category/list: the paged list; with ?category_id= one category with its parents."""

    # Also read by the product add and category management screens.
    policy = requires("Category", "VIEW", ("Product", "ADD"), ("Product", "EDIT"), ("Category Management", "VIEW"))

    def get(self, request):
        q = request.query_params
        records, total = selectors.list_categories(
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            category_id=int(q["category_id"]) if q.get("category_id", "").isdigit() else None,
            status=q.get("status", ""),
        )
        return list_response(records, total)


class CategoryTreeView(APIView):
    """GET category/tree: the whole category tree, nested."""

    policy = requires("Category", "VIEW")

    def get(self, request):
        return ok(
            records=selectors.category_tree(country_id=country_id_from(request), language_id=language_id_from(request))
        )


class CategoryChildrenView(APIView):
    """GET category/list/parent (top level) and category/list/parent/<id> (children), for dropdowns."""

    policy = CategoryListView.policy

    def get(self, request, parent_id: int | None = None):
        records = selectors.children_of(
            country_id=country_id_from(request), language_id=language_id_from(request), parent_id=parent_id
        )
        return ok(records=records)


class CategoryCreateView(APIView):
    policy = requires("Category", "ADD")

    def post(self, request):
        data = parse_category_input(request.data, status_required=False)
        if isinstance(data, str):
            return fail(data)
        try:
            services.create_category(user=request.user, country_id=country_id_from(request), data=data.as_dict())
        except services.CategoryError as error:
            return fail(str(error))
        return ok("Category has been created successfully.")


class CategoryUpdateView(APIView):
    policy = requires("Category", "EDIT")

    def post(self, request, category_id: int):
        data = parse_category_input(request.data, status_required=True)
        if isinstance(data, str):
            return fail(data)
        try:
            category = services.update_category(
                category_id=category_id, country_id=country_id_from(request), data=data.as_dict()
            )
        except services.CategoryError as error:
            return fail(str(error))
        if category is None:
            return fail("Category not found.")
        return ok("Category has been updated successfully.")


class CategoryDeleteView(APIView):
    policy = requires("Category", "DELETE")

    def delete(self, request, category_id: int):
        try:
            services.delete_category(category_id)
        except services.CategoryError as error:
            return fail(str(error))
        return ok("Category has been deleted successfully.")


class CategoryStatusView(APIView):
    policy = requires("Category", "EDIT")

    def post(self, request):
        category_id, status = request.data.get("id"), request.data.get("status")
        if not str(category_id or "").isdigit() or status in (None, ""):
            return fail("The id and status fields are required.")
        if not services.change_status(int(category_id), str(status).lower() in ("1", "true")):
            return fail("Category not found.")
        return ok("Status has been updated successfully.")


class CategorySearchView(APIView):
    """GET get_category: category search for the product form (and the storefront's category list). Public
    like Laravel's, it only reads active categories."""

    policy = PUBLIC
    authentication_classes: list = []

    def get(self, request):
        q = request.query_params
        limit = int(q["per_page"]) if q.get("per_page", "").isdigit() and int(q["per_page"]) > 0 else 10
        page = int(q["page"]) if q.get("page", "").isdigit() and 0 < int(q["page"]) <= 100_000 else 1
        ids = {"country_id": country_id_from(request), "language_id": language_id_from(request)}
        paging = {"limit": limit, "offset": (page - 1) * limit}
        if q.get("type") == "search":
            records = selectors.search_categories(**ids, keyword=q.get("keyword", ""), **paging)
        else:
            records = selectors.top_level_categories(**ids, **paging)
        return ok(records=records)
