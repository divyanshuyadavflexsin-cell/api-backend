from rest_framework.views import APIView

from apps.accounts import role_services
from apps.accounts.people import PersonError
from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import vendor_selectors as selectors
from . import vendor_services
from .vendor_detail import vendor_detail
from .vendor_scopes import vendors_visible_to


class VendorListView(APIView):
    """GET admin/vendors: the vendors of the selected country, for an admin or sub admin (page, per_page, keyword,
    orderby, orderto, alphabetic_search, status 0 to 3)."""

    policy = requires("User Management", "VIEW", ("Role management", "VIEW"))

    def get(self, request):
        records, total = selectors.list_vendors(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request),
            status=request.query_params.get("status", ""),
        )
        return list_response(records, total)


class VendorDetailView(APIView):
    """GET admin/vendor-details/<id>: the application of a vendor of the selected country, with its comments."""

    policy = requires("User Management", "VIEW")

    def get(self, request, vendor_id):
        vendor = vendors_visible_to(request.user, country_id_from(request)).filter(pk=vendor_id).first()
        if vendor is None:
            return fail("User not found!")
        return ok(**vendor_detail(vendor))


class VendorRoleView(APIView):
    """POST admin/vendor/updateRole {vendor_id, role_id}."""

    policy = requires("Role management", "EDIT")

    def post(self, request):
        try:
            name = role_services.assign_vendor_role(
                user=request.user, vendor_id=request.data.get("vendor_id"), role_id=request.data.get("role_id")
            )
        except role_services.RoleError as error:
            return fail(str(error))
        return ok("Vendor role updated successfully.", role_name=name)


class VendorStatusView(APIView):
    """POST admin/vendor/updateStatus {id, status}: 0 inactive, 1 pending, 2 approved, 3 disapproved."""

    policy = requires("User Management", "EDIT")

    def post(self, request):
        language = str(request.data.get("language_code") or "en")
        try:
            vendor, mail = vendor_services.set_status(
                actor=request.user,
                country_id=country_id_from(request),
                vendor_id=request.data.get("id"),
                status=request.data.get("status"),
            )
        except PersonError as error:
            return fail(str(error))
        if mail:
            vendor_services.send_decision(vendor, mail, language)
        return ok("Vendor status updated successfully.")


class VendorMoreInfoView(APIView):
    """POST admin/vendor/request-more-info {id}: mails the waiting comments and the link to correct the application."""

    policy = requires("User Management", "EDIT")

    def post(self, request):
        try:
            vendor_services.request_more_info(
                actor=request.user,
                country_id=country_id_from(request),
                vendor_id=request.data.get("id"),
                language=str(request.data.get("language_code") or "en"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("Requested more info successfully.")


class VendorCommentsView(APIView):
    """GET admin/comments?user_id=: a vendor's comments. POST admin/comments {user_id, type, comment, status}."""

    policy = {"GET": requires("User Management", "VIEW"), "POST": requires("User Management", "EDIT")}

    def get(self, request):
        try:
            rows = vendor_services.comments_of(
                actor=request.user, country_id=country_id_from(request), vendor_id=request.query_params.get("user_id")
            )
        except PersonError as error:
            return fail(str(error))
        return ok(records=rows)

    def post(self, request):
        try:
            row = vendor_services.add_comment(
                actor=request.user,
                country_id=country_id_from(request),
                vendor_id=request.data.get("user_id"),
                section=request.data.get("type"),
                comment=request.data.get("comment"),
                status=request.data.get("status", "0"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("Comment added successfully", id=row.pk)


class VendorCommentStatusView(APIView):
    policy = requires("User Management", "EDIT")

    def post(self, request):
        try:
            vendor_services.set_comment_status(
                actor=request.user,
                country_id=country_id_from(request),
                comment_id=request.data.get("id"),
                status=request.data.get("status"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("Status updated successfully")
