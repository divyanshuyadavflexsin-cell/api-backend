from rest_framework.views import APIView

from apps.authn.policy import requires
from apps.common.api import ListParams, country_id_from, fail, list_response, ok

from . import customer_email
from . import customer_selectors as selectors
from . import customer_services as services
from .customer_input import parse_customer_input
from .people import PersonError
from .person_input import PersonInputError


class CustomerListView(APIView):
    """GET users?user_type=user (page, per_page, keyword, orderby, orderto, alphabetic_search, status). Only customers
    are listed here; staff, sub admins and vendors have their own screens."""

    policy = requires("User Management", "VIEW", ("User Management", "EDIT"))

    def get(self, request, kind: str = ""):
        asked = kind or request.query_params.get("user_type", "user")
        if asked != "user":
            return fail("Only customers are listed here.")
        records, total = selectors.list_customers(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request),
            active=request.query_params.get("status", ""),
        )
        return list_response(records, total)


class CustomerUpdateView(APIView):
    """GET user/update/{id}: the customer's record. POST: change the customer."""

    policy = {
        "GET": requires("User Management", "VIEW", ("User Management", "EDIT")),
        "POST": requires("User Management", "EDIT"),
    }

    def get(self, request, customer_id: int):
        records, _ = selectors.list_customers(
            user=request.user,
            country_id=country_id_from(request),
            params=ListParams.from_request(request),
            customer_id=customer_id,
        )
        return ok(records=records)

    def post(self, request, customer_id: int):
        try:
            data = parse_customer_input(request.data)
            customer, new_email = services.update_customer(
                actor=request.user, country_id=country_id_from(request), customer_id=customer_id, data=data
            )
        except (PersonInputError, PersonError) as error:
            return fail(str(error))
        if not new_email:
            return ok("User has been updated successfully", change_email=False)
        customer_email.send_code(customer, data["email"], str(request.data.get("language_code") or "en"))
        return ok(
            "User has been updated successfully. To change the email, enter the code sent to the new address.",
            change_email=True,
            user_id=customer_id,
        )


class CustomerEmailCodeView(APIView):
    """POST user/send/otp {id, email}: a new code for the new address (when the first one was lost or expired)."""

    policy = requires("User Management", "EDIT")

    def post(self, request):
        try:
            customer_email.request_change(
                actor=request.user,
                country_id=country_id_from(request),
                customer_id=request.data.get("id"),
                email=str(request.data.get("email") or "").strip().lower(),
                language=str(request.data.get("language_code") or "en"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("OTP has been sent to your requested email address.")


class CustomerEmailConfirmView(APIView):
    """POST user/verify/otp {id, email, otp}: sets the new email when the code was sent to exactly that address."""

    policy = requires("User Management", "EDIT")

    def post(self, request):
        try:
            customer_email.confirm_change(
                actor=request.user,
                country_id=country_id_from(request),
                customer_id=request.data.get("id"),
                email=request.data.get("email"),
                code=str(request.data.get("otp") or ""),
                language=str(request.data.get("language_code") or "en"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("Email has been updated Succesfully. Thanks!")


class CustomerStatusView(APIView):
    policy = requires("User Management", "EDIT")

    def post(self, request):
        user_id, status = request.data.get("user_id"), str(request.data.get("status", "")).lower()
        if not str(user_id).isdigit():
            return fail("The user id field is required.")
        if status in ("", "none"):
            return fail("The status field is required.")
        try:
            services.set_status(
                actor=request.user,
                country_id=country_id_from(request),
                customer_id=int(user_id),
                active=status not in ("0", "false", "inactive", "no"),
            )
        except PersonError as error:
            return fail(str(error))
        return ok("Status has been updated successfully.")


class CustomerDeleteView(APIView):
    policy = requires("User Management", "DELETE")

    def delete(self, request, customer_id: int):
        if not services.delete_customer(
            actor=request.user, country_id=country_id_from(request), customer_id=customer_id
        ):
            return fail("User not found")
        return ok("User has been delete successfully.")
