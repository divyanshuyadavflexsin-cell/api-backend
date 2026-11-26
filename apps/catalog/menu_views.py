from rest_framework.views import APIView

from apps.authn.policy import PUBLIC, requires
from apps.common.api import country_id_from, fail, language_id_from, ok

from . import menu_selectors as selectors
from . import menu_services as services


class _PublicRead(APIView):
    """The storefront reads these menus without signing in, as it always did. They hold no private data."""

    policy = PUBLIC
    authentication_classes: list = []
    kind: int

    def _ids(self, request):
        return {"country_id": country_id_from(request), "language_id": language_id_from(request)}


class DropdownCategoryView(_PublicRead):
    """POST dropdown_category: top-level categories and their children, flagged when shown in the dropdown."""

    def post(self, request):
        return ok(records=selectors.dropdown_categories(**self._ids(request)))


class SidebarCategoryView(_PublicRead):
    """POST sidebar_category: the category tree for the side navigation, flagged when shown."""

    def post(self, request):
        return ok(records=selectors.sidebar_categories(**self._ids(request)))


class UpdateMenuCategoriesView(APIView):
    """POST create_update_sidebar_category: which categories a menu shows. Laravel let anyone call this."""

    policy = requires("Category Management", "EDIT")

    def post(self, request):
        kind = str(request.data.get("type", "")).strip()
        if not request.data.get("category_id") and request.data.get("category_id") != 0:
            return fail("The category id field is required.")
        if kind not in ("0", "1"):
            return fail("The type field is required." if not kind else "The selected type is invalid.")
        services.set_menu_categories(int(kind), services.parse_ids(request.data.get("category_id")))
        return ok("Category update successfully")
