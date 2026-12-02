"""Creating, changing and deleting roles (Laravel `RolesController`).

Laravel checked nothing on update and delete: any signed-in user could edit ANY role by its id, including their own, and
so give themselves every permission. Here a role may only be changed by its owner (or an admin), and nobody can
switch on a permission they do not hold themselves.
"""

import json

from django.db import transaction
from django.utils import timezone

from apps.authn.policy import can

from .models import Role, StaffMember, Subadmin, User
from .role_catalog import LEGACY_MODULES, catalog_for


class RoleError(ValueError):
    """A refusal with a message that is safe to show the admin."""


def owner_ids_visible_to(user) -> set[int] | None:
    """Whose roles the user sees. None means everyone's (an admin).

    Their own. A staff member or sub admin also sees the roles of the person who created them, so a vendor's staff share
    the vendor's roles (to give them to the people they add). But NOT when that person is an admin or sub admin: the
    admin's roles are the admin's own, and someone the admin added should not inherit every one of them."""
    if user.user_type == "admin":
        return None
    ids = {user.pk}
    if user.user_type == "staff":
        created = StaffMember.objects.filter(user=user).values_list("created_by", flat=True).first()
    elif user.user_type == "sub_admin":
        created = Subadmin.objects.filter(user=user).values_list("created_by", flat=True).first()
    else:
        created = None
    if created and not User.objects.filter(pk=int(created), user_type__in=("admin", "sub_admin")).exists():
        ids.add(int(created))
    return ids


def clean_permission(raw, user) -> str:
    """The permission text to store (JSON), checked against the module list. Anything unknown is refused, and a
    user who is not an admin cannot switch on what they do not have."""
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            raise RoleError("The permission field must be valid.") from None
    if not isinstance(data, list):
        raise RoleError("The permission field must be valid.")
    catalog = catalog_for(user)
    submitted: dict[str, dict[str, bool]] = {}
    for module in data:
        if not isinstance(module, dict):
            raise RoleError("The permission field must be valid.")
        name = str(module.get("name", ""))
        if name not in catalog and name not in LEGACY_MODULES:
            raise RoleError(f"Unknown permission module '{name}'.")
        actions = {}
        for item in module.get("permission") or []:
            action = str(item.get("name", "")) if isinstance(item, dict) else ""
            if name in catalog and action not in catalog[name]:
                raise RoleError(f"Unknown action '{action}' for '{name}'.")
            actions[action] = bool(item.get("is_checked")) if isinstance(item, dict) else False
        submitted[name] = {"_on": bool(module.get("is_checked")), **actions}

    out = []
    for name, allowed in catalog.items():
        mine = submitted.get(name, {})
        on = mine.get("_on", False)
        entries = [{"name": a, "is_checked": bool(mine.get(a, False))} for a in allowed]
        if user.user_type != "admin" and name != "Select Marketplace":
            for entry in entries:
                if on and entry["is_checked"] and not can(user, name, entry["name"]):
                    raise RoleError(f"You cannot give a permission you do not have: {name} {entry['name']}.")
            if on and not any(can(user, name, a) for a in allowed):
                raise RoleError(f"You cannot give a permission you do not have: {name}.")
        out.append({"name": name, "is_checked": on, "permission": entries})
    for name in LEGACY_MODULES & submitted.keys():  # old module names are kept as they were sent
        old = submitted[name]
        out.append(
            {
                "name": name,
                "is_checked": old["_on"],
                "permission": [{"name": a, "is_checked": v} for a, v in old.items() if a != "_on"],
            }
        )
    return json.dumps(out)


def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise RoleError("The name field is required.")
    if len(name) > 255:
        raise RoleError("The name may not be greater than 255 characters.")
    return name


def _duplicate(owner_id: int, country_id: int, name: str, *, exclude: int | None = None) -> bool:
    return (
        Role.objects.filter(guard_name=str(owner_id), country_id=country_id, name__iexact=name)
        .exclude(pk=exclude)
        .exists()
    )


@transaction.atomic
def create_role(*, user, country_id: int, name: str, permission) -> Role:
    name = _check_name(name)
    if _duplicate(user.pk, country_id, name):
        raise RoleError("The role name you have chosen already exists")
    now = timezone.now()
    return Role.objects.create(
        name=name,
        guard_name=str(user.pk),  # the owner: the legacy column called guard_name holds the creator's user id
        country_id=country_id,
        permission=clean_permission(permission, user),
        created_at=now,
        updated_at=now,
    )


def role_for_change(user, role_id: int) -> Role | None:
    """The role, if the user may change it: an admin any role that has an owner, others only their own."""
    role = Role.objects.filter(pk=role_id).first()
    if role is None or not (role.guard_name or "").strip():
        return None  # the built-in roles (admin, user, supplier) have no owner and are not editable here
    if user.user_type == "admin" or role.guard_name == str(user.pk):
        return role
    return None


NOT_YOURS = (
    "You can only change roles you created. This role belongs to someone else: ask the person who created it, or an "
    "administrator."
)


def refusal_for(user, role_id: int, country_id: int | None = None) -> str:
    """Why a change was refused. A role the user can see but did not create says so; any other id stays "not found"
    (it must not tell a stranger which role ids exist)."""
    seen = Role.objects.filter(pk=role_id).exclude(guard_name="")
    owners = owner_ids_visible_to(user)
    if owners is not None:
        seen = seen.filter(guard_name__in=[str(i) for i in owners])
    return NOT_YOURS if seen.exists() else "Role not found."


@transaction.atomic
def update_role(*, user, role_id: int, name: str, permission) -> Role | None:
    role = role_for_change(user, role_id)
    if role is None:
        return None
    name = _check_name(name)
    if role.guard_name.isdigit() and _duplicate(int(role.guard_name), role.country_id or 1, name, exclude=role.pk):
        raise RoleError("The role name you have chosen already exists")
    role.name, role.permission, role.updated_at = name, clean_permission(permission, user), timezone.now()
    role.save()  # takes effect at once: permissions are read from the role on every request
    return role


@transaction.atomic
def delete_role(*, user, role_id: int) -> bool:
    role = role_for_change(user, role_id)
    if role is None:
        return False
    assigned = User.objects.filter(role=role.pk, is_deleted=False).count()
    if assigned:
        raise RoleError(f"This role is given to {assigned} user(s). Change their role first, then delete it.")
    role.delete()
    return True


@transaction.atomic
def assign_vendor_role(*, user, vendor_id, role_id) -> str:
    """Give a vendor a role (Laravel `updateVendorRole`). Returns the role name.

    Only an admin may do this, and only with a role that has an owner: Laravel accepted any role id, including the
    built-in ones, so a vendor could be handed a role nobody had checked."""
    if user.user_type != "admin":
        raise RoleError("Only an admin can give a vendor a role.")
    if not str(vendor_id).isdigit() or not str(role_id).isdigit():
        raise RoleError("The vendor id and the role id must be numbers.")
    vendor = User.objects.filter(pk=int(vendor_id), is_deleted=False).first()
    if vendor is None:
        raise RoleError("Vendor not found!")
    if vendor.user_type != "vendor":
        raise RoleError("Provided user is not a vendor.")
    role = Role.objects.filter(pk=int(role_id)).first()
    if role is None or not (role.guard_name or "").strip():
        raise RoleError("Role not found!")
    vendor.role, vendor.updated_at = role.pk, timezone.now()
    vendor.save(update_fields=["role", "updated_at"])
    return role.name
