from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts import shopper_services
from apps.common.api import fail as _fail
from apps.common.api import ok as _ok
from apps.common.messages import language_of, say
from apps.common.storefront import ascii_int, body, clean_text, value

from . import password_reset as service
from .policy import AUTHENTICATED, PUBLIC

MIN_LENGTH = 8
MAX_LENGTH = 128  # hashing a huge password is a cheap way to burn CPU


def _language(request) -> str:
    """`language_code` comes in the query string (the app appends it to every call) or in the body."""
    return language_of(value(request, "language_code", "en"))


class _Said:
    """Every refusal and success is worded in the shopper's language (Laravel translated them all)."""

    def fail(self, message):
        return _fail(say(message, _language(self.request)))

    def ok(self, message, **data):
        return _ok(say(message, _language(self.request)), **data)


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
    if clean_text(password) != password:
        return "The password is not valid."
    if len(password) > MAX_LENGTH:
        return f"The password may not be greater than {MAX_LENGTH} characters."
    if len(password) < MIN_LENGTH:
        return f"The password must be at least {MIN_LENGTH} characters."
    if not confirm:
        return f"The {confirm_label} field is required."
    if password != confirm:
        if confirm_key == "password_confirmation":  # Laravel's `confirmed` rule wording (change_password)
            return "The password confirmation does not match."
        return f"The {confirm_label} and password must match."
    return None


class _PublicPasswordView(_Said, APIView):
    """These are used before signing in, so no account is needed; they are rate limited instead."""

    policy = PUBLIC
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password"


class ForgetPasswordView(_PublicPasswordView):
    """POST forget_password: emails a 6 digit code."""

    def post(self, request):
        email = clean_text(str(body(request).get("email") or "")).strip()
        if problem := _email_problem(email):
            return self.fail(problem)
        try:
            service.request_code(email, _language(request))
        except service.ResetError as error:
            return self.fail(str(error))
        return self.ok("Your otp has been sent to your email.")


class VerifyOtpView(_PublicPasswordView):
    """POST verify_otp: checks the code and answers with the `reset_token` the next step needs."""

    def post(self, request):
        data = body(request)
        email, code = clean_text(str(data.get("email") or "")).strip(), clean_text(str(data.get("otp") or "")).strip()
        if not email:
            return self.fail("The email field is required.")
        if not code:
            return self.fail("The otp field is required.")
        try:
            user, reset_token = service.verify_code(email, code)
        except service.ResetError as error:
            return self.fail(str(error))
        shopper_services.activate_if_pending(user)  # the sign-up confirmation is this same code
        return self.ok(
            "OTP has been verified successfully.", user_id=user.pk, country_id=user.country_id, reset_token=reset_token
        )


class ResetPasswordView(_PublicPasswordView):
    """POST reset_password: sets the new password. Needs the `reset_token` from `verify_otp`."""

    def post(self, request):
        data = body(request)
        if problem := _password_problem(data, confirm_key="confirm_password", confirm_label="confirm password"):
            return self.fail(problem)
        if ascii_int(data.get("user_id")) is None:
            return self.fail("The user id field is required.")
        token_missing = not str(data.get("reset_token") or "")
        if token_missing and not settings.RESET_TOKEN_OPTIONAL:
            return self.fail("The reset token field is required.")
        if not token_missing and clean_text(str(data["reset_token"])) != str(data["reset_token"]):
            return self.fail("The reset token field is required.")
        try:
            service.reset_password(
                ascii_int(data["user_id"]),
                str(data.get("reset_token") or ""),
                str(data["password"]),
                _language(request),
            )
        except service.ResetError as error:
            return self.fail(str(error))
        return self.ok("Password changed successfully, Please Login.")


class ChangePasswordView(_Said, APIView):
    """POST change_password: a signed-in user changes their own password."""

    policy = AUTHENTICATED

    def post(self, request):
        data = body(request)
        if not str(data.get("current_password") or ""):
            return self.fail("The current password field is required.")
        current = str(data["current_password"])
        if len(current) > 256 or clean_text(current) != current:
            return self.fail("Your current password does not match.")
        if problem := _password_problem(
            data, confirm_key="password_confirmation", confirm_label="password confirmation"
        ):
            return self.fail(problem)
        try:
            service.change_password(
                request.user, str(data["current_password"]), str(data["password"]), keep_token=request.auth
            )
        except service.ResetError as error:
            return self.fail(str(error))
        return self.ok("Password has been changed successfully.")
