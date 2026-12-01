from datetime import datetime, timezone

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from user_agents import parse as parse_user_agent

from apps.accounts.models import User, UserAgentInfo, UserDevice
from apps.common.api import fail, ok

from .authentication import account_is_active
from .payload import login_payload, role_permissions
from .policy import AUTHENTICATED, PANEL_USER, PUBLIC
from .tokens import issue_token

BAD_LOGIN = "The username or password is incorrect. Please try again."


def _client_ip(request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")


def _validation_error(email: str, password: str) -> str | None:
    """Laravel's `required|string|email` and `required|string`, with its messages."""
    if not email:
        return "The email field is required."
    try:
        validate_email(email)
    except DjangoValidationError:
        return "The email must be a valid email address."
    if not password:
        return "The password field is required."
    return None


class LoginView(APIView):
    """POST /login. Same checks, in the same order and with the same messages as the Laravel login."""

    policy = PUBLIC
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"  # new: 10 attempts a minute per client. Laravel had no limit on password guessing.

    def post(self, request):
        data = request.data
        email, password = str(data.get("email") or "").strip(), str(data.get("password") or "")
        error = _validation_error(email, password)
        if error:  # sic: validation failures used "success", not "status", in Laravel
            return Response({"success": False, "message": error, "code": 200})

        # email__iexact: MySQL compared emails without regard to case, so users typed them in any case.
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            return fail(BAD_LOGIN)
        if user.is_deleted:
            return fail("Account is inactive or deleted. Please contact support.")
        if not user.check_password(password):
            return fail(BAD_LOGIN)
        if not account_is_active(user):
            return fail("Account isn't active. Please contact support.")

        agent = parse_user_agent(request.headers.get("user-agent", ""))
        UserAgentInfo.objects.update_or_create(
            user_email=email,
            defaults={
                "ip_address": _client_ip(request),
                "device": agent.device.family,
                "browser": agent.browser.family,
                "operating_system": agent.os.family,
                "login": True,
            },
        )
        if data.get("device_type") and data.get("device_token"):
            UserDevice.objects.update_or_create(
                user=user, defaults={"device_type": data["device_type"], "device_token": data["device_token"]}
            )

        token, expires_at = issue_token(user)
        user.last_login = datetime.now(timezone.utc)
        user.save(update_fields=["last_login"])
        return Response(login_payload(user, token, expires_at))


class LogoutView(APIView):
    """GET /logout. Revokes the token that made the request."""

    policy = AUTHENTICATED

    def get(self, request):
        request.auth.revoked_at = datetime.now(timezone.utc)
        request.auth.save(update_fields=["revoked_at"])
        # Laravel set `login = 1` here, the value for "logged in". It is now 0.
        UserAgentInfo.objects.filter(user_email=request.user.email).update(login=False)
        return ok("Successfully logged out.")


class MeView(APIView):
    """GET me: who the server says the caller is, and what their role allows RIGHT NOW (read from the database).

    The admin keeps a copy of the permissions in the browser to draw the menu, but a browser copy can be edited by
    whoever owns the browser. The admin refreshes its copy from here, and its server checks a page request against this
    answer, never against the browser's copy."""

    policy = PANEL_USER

    def get(self, request):
        user = request.user
        return ok(records={"user_type": user.user_type, "role": user.role, "permissions": role_permissions(user)})
