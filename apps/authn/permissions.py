import logging

from django.conf import settings
from rest_framework.permissions import BasePermission

from .policy import allows, policy_of

logger = logging.getLogger("apps.authn.policy")


class PolicyPermission(BasePermission):
    """The central gate: every API view is checked against the policy it declares. No policy, no access.

    POLICY_MODE=audit lets denied requests through but logs each one ("WOULD DENY"). That is for the first days of a
    rollout against real traffic, to find screens that rely on a permission the old panel never checked.
    """

    message = "You do not have permission to do this."

    def has_permission(self, request, view):
        policy = policy_of(view, request.method)
        audit = getattr(settings, "POLICY_MODE", "enforce") == "audit"
        if policy is None:  # never let through, even in audit mode: nobody said who may call it
            logger.error("%s declares no policy: refused", type(view).__name__)
            return False
        if allows(policy, request.user):
            return True
        if audit and request.user and request.user.is_authenticated:
            logger.warning(
                "WOULD DENY %s %s for user %s (needs %s)",
                request.method,
                request.path,
                request.user.pk,
                policy,
            )
            return True
        return False
