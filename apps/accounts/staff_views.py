from rest_framework.views import APIView

from apps.authn.policy import can, requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import staff_selectors as selectors
from . import staff_services as services
from .people import PersonError
from .staff_input import StaffInputError, parse_staff_input


class StaffListView(APIView):
    """GET staff/list: the staff members the user may see (page, per_page, keyword, orderby, orderto,
    alphabetic_search). `staff_id` gives one member, `status=1` or `0` only the working or switched off ones.
    The store form reads it with `is_limit=0` to pick staff (it passes `status=1`)."""

    policy = requires("Staff Member", "VIEW", ("Store", "ADD"), ("Store", "EDIT"))

    def get(self, request):
        staff_id = request.query_params.get("staff_id", "")
        records, total = selectors.list_staff(
            user=request.user,
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            staff_id=int(staff_id) if staff_id.isdigit() else None,
            active=request.query_params.get("status", ""),
        )
        return list_response(records, total)


class _StaffSaveView(APIView):
    def save(self, request, *, staff_user_id=None, draft=False):
        country_id = country_id_from(request)
        try:
            data = parse_staff_input(request.data, draft=draft)
            staff, send = services.save_staff(
                actor=request.user, country_id=country_id, data=data, staff_user_id=staff_user_id, draft=draft
            )
        except (StaffInputError, PersonError) as error:
            return fail(str(error))
        if send:
            services.invite(staff, data["from_language"])
        return ok(self.message(staff_user_id, draft, send), user_id=staff.pk)

    @staticmethod
    def message(staff_user_id, draft, invited) -> str:
        if draft:
            return "Staff has been created in draft successfully."
        if staff_user_id is not None:
            return "Staff has been updated successfully"
        return "Staff has been created successfully. A mail has been sent to the staff member to choose a password."


class StaffCreateView(_StaffSaveView):
    policy = requires("Staff Member", "ADD")

    def post(self, request):
        return self.save(request)


class StaffUpdateView(_StaffSaveView):
    """GET staff/update/{id}: the member's record in each language. POST: change the member."""

    policy = {
        "GET": requires("Staff Member", "VIEW", ("Staff Member", "EDIT")),
        "POST": requires("Staff Member", "EDIT"),
    }

    def get(self, request, staff_user_id: int):
        records, _ = selectors.list_staff(
            user=request.user,
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            staff_id=staff_user_id,
        )
        return ok(records=records)

    def post(self, request, staff_user_id: int):
        return self.save(request, staff_user_id=staff_user_id)


class StaffDraftView(_StaffSaveView):
    """POST staff/save-staff_member-in-draft. With a `user_id` it changes that member (needs the EDIT permission)."""

    policy = requires("Staff Member", "ADD", ("Staff Member", "EDIT"))

    def post(self, request):
        user_id = request.data.get("user_id")
        if user_id not in (None, ""):
            if not can(request.user, "Staff Member", "EDIT"):
                return fail("You do not have permission to do this.", code=403, http_status=403)
            return self.save(request, staff_user_id=int(user_id) if str(user_id).isdigit() else 0, draft=True)
        if not can(request.user, "Staff Member", "ADD"):
            return fail("You do not have permission to do this.", code=403, http_status=403)
        return self.save(request, draft=True)


class StaffDeleteView(APIView):
    policy = requires("Staff Member", "DELETE")

    def delete(self, request, staff_user_id: int):
        if not services.delete_staff(
            actor=request.user, country_id=country_id_from(request), staff_user_id=staff_user_id
        ):
            return fail("Staff member not found")
        return ok("Staff has been deleted successfully.")
