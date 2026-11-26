from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.common.api import fail, ok

from . import password_reset as service
from .policy import AUTHENTICATED, PUBLIC

MIN_LENGTH = 8


def _language(request) -> str:
    code = str(request.data.get("language_code") or "en")
    return code if code in ("en", "es") else "en"


def _email_problem(email: str) -> str | None:
    if not email:
        return "The email field is required."
    try:
        validate_email(email)
    except DjangoValidationError:
        return "The email must be a valid email address."
    return None


def _password_problem(data, *, confirm_key: str, confirm_label: str) -> str | None:
    password, confirm = str(data.get("password") or ""), str(data.get(confirm_key) or "")
    if not password:
        return "The password field is required."
    if len(password) < MIN_LENGTH:
        return f"The password must be at least {MIN_LENGTH} characters."
    if not confirm:
        return f"The {confirm_label} field is required."
    if password != confirm:
        return f"The {confirm_label} and password must match."
    return None


class _PublicPasswordView(APIView):
    """These are used before signing in, so no account is needed; they are rate limited instead."""

    policy = PUBLIC
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password"


class ForgetPasswordView(_PublicPasswordView):
    """POST forget_password: emails a 6 digit code."""

    def post(self, request):
        email = str(request.data.get("email") or "").strip()
        if problem := _email_problem(email):
            return fail(problem)
        try:
            service.request_code(email, _language(request))
        except service.ResetError as error:
            return fail(str(error))
        return ok("Your otp has been sent to your email.")


class VerifyOtpView(_PublicPasswordView):
    """POST verify_otp: checks the code and answers with the `reset_token` the next step needs."""

    def post(self, request):
        email, code = str(request.data.get("email") or "").strip(), str(request.data.get("otp") or "").strip()
        if not email:
            return fail("The email field is required.")
        if not code:
            return fail("The otp field is required.")
        try:
            user, reset_token = service.verify_code(email, code)
        except service.ResetError as error:
            return fail(str(error))
        return ok(
            "OTP has been verified successfully.", user_id=user.pk, country_id=user.country_id, reset_token=reset_token
        )


class ResetPasswordView(_PublicPasswordView):
    """POST reset_password: sets the new password. Needs the `reset_token` from `verify_otp`."""

    def post(self, request):
        data = request.data
        if problem := _password_problem(data, confirm_key="confirm_password", confirm_label="confirm password"):
            return fail(problem)
        if not str(data.get("user_id") or "").isdigit():
            return fail("The user id field is required.")
        if not str(data.get("reset_token") or ""):
            return fail("The reset token field is required.")
        try:
            service.reset_password(
                int(data["user_id"]), str(data["reset_token"]), str(data["password"]), _language(request)
            )
        except service.ResetError as error:
            return fail(str(error))
        return ok("Password changed successfully, Please Login.")


class ChangePasswordView(APIView):
    """POST change_password: a signed-in user changes their own password."""

    policy = AUTHENTICATED

    def post(self, request):
        data = request.data
        if not str(data.get("current_password") or ""):
            return fail("The current password field is required.")
        if problem := _password_problem(
            data, confirm_key="password_confirmation", confirm_label="password confirmation"
        ):
            return fail(problem)
        try:
            service.change_password(
                request.user, str(data["current_password"]), str(data["password"]), keep_token=request.auth
            )
        except service.ResetError as error:
            return fail(str(error))
        return ok("Password has been changed successfully.")
