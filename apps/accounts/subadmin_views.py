from rest_framework.views import APIView

from apps.authn.policy import can, requires
from apps.common.api import ListParams, country_id_from, fail, language_id_from, list_response, ok

from . import subadmin_selectors as selectors
from . import subadmin_services as services
from .people import PersonError
from .person_input import PersonInputError
from .subadmin_input import parse_subadmin_input


class SubadminListView(APIView):
    """GET subadmin/list (page, per_page, keyword, orderby, orderto, alphabetic_search). `id` gives one sub admin."""

    policy = requires("Sub Admin", "VIEW", ("Sub Admin", "EDIT"))

    def get(self, request):
        one = request.query_params.get("id", "")
        records, total = selectors.list_subadmins(
            user=request.user,
            country_id=country_id_from(request),
            language_id=language_id_from(request),
            params=ListParams.from_request(request),
            user_id=int(one) if one.isdigit() else None,
        )
        return list_response(records, total)


class _SaveView(APIView):
    def save(self, request, *, user_id=None, draft=False):
        try:
            data = parse_subadmin_input(request.data, draft=draft)
            person, send = services.save_subadmin(
                actor=request.user, country_id=country_id_from(request), data=data, user_id=user_id, draft=draft
            )
        except (PersonInputError, PersonError) as error:
            return fail(str(error))
        if send:
            services.invite(person, data["from_language"])
        if draft:
            message = "Sub admin has been created in draft successfully."
        elif user_id is not None:
            message = "Sub admin has been updated successfully."
        else:
            message = "Sub admin has been created successfully. A mail has been sent to choose a password."
        return ok(message, user_id=person.pk)


class SubadminCreateView(_SaveView):
    policy = requires("Sub Admin", "ADD")

    def post(self, request):
        return self.save(request)


class SubadminUpdateView(_SaveView):
    policy = requires("Sub Admin", "EDIT")

    def post(self, request, user_id: int):
        return self.save(request, user_id=user_id)


class SubadminDraftView(_SaveView):
    """POST subadmin/add-in-draft. With a `user_id` it changes that sub admin, which needs the EDIT permission."""

    policy = requires("Sub Admin", "ADD", ("Sub Admin", "EDIT"))

    def post(self, request):
        user_id = request.data.get("user_id")
        if user_id not in (None, ""):
            if not can(request.user, "Sub Admin", "EDIT"):
                return fail("You do not have permission to do this.", code=403, http_status=403)
            return self.save(request, user_id=int(user_id) if str(user_id).isdigit() else 0, draft=True)
        if not can(request.user, "Sub Admin", "ADD"):
            return fail("You do not have permission to do this.", code=403, http_status=403)
        return self.save(request, draft=True)


class SubadminDeleteView(APIView):
    policy = requires("Sub Admin", "DELETE")

    def delete(self, request, user_id: int):
        if not services.delete_subadmin(actor=request.user, country_id=country_id_from(request), user_id=user_id):
            return fail("Sub admin not found")
        return ok("Record has been deleted successfully.")
