from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, ok

from . import role_selectors as selectors
from . import role_services as services


class RoleListView(APIView):
    """GET roles[/id]: the roles the user can see. Keeps the old `Roles` and `paginate` answer."""

    # Also read by the screens that give a role to a person (staff, sub admin, vendor).
    policy = requires(
        "Role management",
        "VIEW",
        ("Staff Member", "ADD"),
        ("Staff Member", "EDIT"),
        ("Sub Admin", "ADD"),
        ("Sub Admin", "EDIT"),
    )

    def get(self, request, role_id: int | None = None):
        wanted = role_id or (
            int(request.query_params["role_id"]) if request.query_params.get("role_id", "").isdigit() else None
        )
        records, total = selectors.list_roles(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request),
            role_id=wanted,
            include_system=request.query_params.get("system") == "1",
        )
        return Response(
            {
                "status": True,
                "Roles": records,
                "paginate": [{"total_records": total, "current_page_records": len(records)}],
                "code": 200,
            }
        )


class PermissionTemplateView(APIView):
    """GET permission: the modules and actions a new role can switch on."""

    policy = requires("Role management", "ADD", ("Role management", "EDIT"))

    def get(self, request):
        return ok(records=selectors.permission_template(request.user))


class RoleCreateView(APIView):
    policy = requires("Role management", "ADD")

    def post(self, request):
        try:
            services.create_role(
                user=request.user,
                country_id=country_id_from(request),
                name=request.data.get("name"),
                permission=request.data.get("permission"),
            )
        except services.RoleError as error:
            return fail(str(error))
        return ok("Role created successfully.")


class RoleUpdateView(APIView):
    policy = requires("Role management", "EDIT")

    def post(self, request, role_id: int):
        try:
            role = services.update_role(
                user=request.user,
                role_id=role_id,
                name=request.data.get("name"),
                permission=request.data.get("permission"),
            )
        except services.RoleError as error:
            return fail(str(error))
        if role is None:
            return fail(services.refusal_for(request.user, role_id))
        return ok("Role has been updated successfully.")


class RoleDeleteView(APIView):
    policy = requires("Role management", "DELETE")

    def delete(self, request, role_id: int):
        try:
            deleted = services.delete_role(user=request.user, role_id=role_id)
        except services.RoleError as error:
            return fail(str(error))
        if not deleted:
            return fail(services.refusal_for(request.user, role_id))
        return ok("Role has been deleted.")
