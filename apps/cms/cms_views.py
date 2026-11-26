from rest_framework.views import APIView

from apps.authn.policy import PUBLIC, requires
from apps.common.api import fail, ok

from . import cms_services as services

MODULE = "CMS Pages"


class CmsListView(APIView):
    """GET cms: every page (draft or published), for the admin."""

    policy = requires(MODULE, "VIEW")

    def get(self, request):
        return ok(data=services.list_pages())


class CmsPublicView(APIView):
    """GET cms/public: the published pages, for the storefront (no sign in)."""

    policy = PUBLIC

    def get(self, request):
        return ok(data=services.public_pages())


class CmsCreateView(APIView):
    """POST cms/create {page, title, content}."""

    policy = requires(MODULE, "ADD")

    def post(self, request):
        try:
            page = services.create_page(
                page=request.data.get("page"), title=request.data.get("title"), content=request.data.get("content")
            )
        except services.CmsError as error:
            return fail(str(error))
        return ok("Page Created Successfully!", data=services.page_dict(page))


class CmsUpdateView(APIView):
    """POST cms/update/<id> {title, content}."""

    policy = requires(MODULE, "EDIT")

    def post(self, request, page_id: int):
        try:
            services.update_page(page_id, title=request.data.get("title"), content=request.data.get("content"))
        except services.CmsError as error:
            return fail(str(error))
        return ok("Page Updated Successfully!")


class CmsActivateView(APIView):
    """POST cms/activate/<id> {is_active}: publish or hide a page."""

    policy = requires(MODULE, "EDIT")

    def post(self, request, page_id: int):
        if request.data.get("is_active") in (None, ""):
            return fail("The is active field is required.")
        try:
            services.set_active(page_id, request.data.get("is_active"))
        except services.CmsError as error:
            return fail(str(error))
        return ok("Success!")


class CmsDestroyView(APIView):
    """DELETE cms/destroy/<id>."""

    policy = requires(MODULE, "DELETE")

    def delete(self, request, page_id: int):
        try:
            services.delete_page(page_id)
        except services.CmsError as error:
            return fail(str(error))
        return ok("Page Deleted Successfully!")
