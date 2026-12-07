"""Who may call what (task B6). One place, enforced on the server for every API request.

Until now the Angular admin was the only enforcement: it hid menu items and buttons, but the old API accepted any
logged-in user's call. Here every endpoint declares a policy, and a central gate (permissions.PolicyPermission plus
middleware.PolicyGateMiddleware) applies it. An endpoint with no policy is refused.

Permissions come from the user's role: `roles.permission` is JSON like
    [{"name": "Product", "is_checked": true, "permission": [{"name": "ADD", "is_checked": true}, ...]}]
Modules are named like the menu ("Product Attribute", "Role management"), actions are VIEW, ADD, EDIT, DELETE.
"""

import json
import re
from dataclasses import dataclass

from apps.accounts.models import Role

PANEL_USER_TYPES = ("admin", "sub_admin", "staff", "vendor")  # customers ("user") never use the panel


@dataclass(frozen=True)
class Policy:
    kind: str  # "public" | "authenticated" | "panel" | "admin" | "permission"
    any_of: tuple[tuple[str, str], ...] = ()  # (module, action) pairs: holding ONE of them is enough

    def __str__(self) -> str:
        return self.kind if self.kind != "permission" else " or ".join(f"{m}:{a}" for m, a in self.any_of)


PUBLIC = Policy("public")  # login, health ... (no account needed)
AUTHENTICATED = Policy("authenticated")  # any signed-in user (logout, my own profile)
PANEL_USER = Policy("panel")  # any signed-in panel user (not a customer), whatever the role: shared helpers
ADMIN_ONLY = Policy("admin")  # the platform admin and nobody else, whatever role or permission another account holds


def requires(module: str, action: str, *alternatives: tuple[str, str]) -> Policy:
    """`requires("Product Attribute", "VIEW", ("Category", "ADD"))`: needs that permission, or one of the others.

    Alternatives exist because the old panel's screens borrow data from other modules (the category form lists
    attributes). They are the permissions of the screens that really call the endpoint.
    """
    return Policy("permission", ((module, action), *alternatives))


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())  # "Promo Code" and "Promocode" are the same module


def permission_list(user) -> list:
    """The user's role permissions (cached on the user object for the length of the request)."""
    cached = getattr(user, "_permission_list", None)
    if cached is None:
        role = Role.objects.filter(pk=user.role).only("permission").first() if user.role else None
        try:
            cached = json.loads(role.permission) if role and role.permission else []
        except ValueError:
            cached = []
        user._permission_list = cached
    return cached


def can(user, module: str, action: str) -> bool:
    """Admins may do everything. Others need the module switched on AND the action ticked in their role."""
    if user.user_type == "admin":
        return True
    if user.user_type not in PANEL_USER_TYPES:
        return False
    wanted = _key(module)
    for entry in permission_list(user):
        if _key(str(entry.get("name", ""))) == wanted and entry.get("is_checked"):
            return any(a.get("name") == action and a.get("is_checked") for a in entry.get("permission") or [])
    return False


def allows(policy: Policy, user) -> bool:
    if policy.kind == "public":
        return True
    if not user or not user.is_authenticated or user.is_deleted:
        return False
    if policy.kind == "authenticated":
        return True
    if policy.kind == "panel":
        return user.user_type in PANEL_USER_TYPES
    if policy.kind == "admin":
        return user.user_type == "admin"
    return any(can(user, module, action) for module, action in policy.any_of)


def policy_of(view, method: str) -> Policy | None:
    """The policy a view declares: one for all methods, or a dict by HTTP method."""
    declared = getattr(view, "policy", None)
    return declared.get(method) if isinstance(declared, dict) else declared
