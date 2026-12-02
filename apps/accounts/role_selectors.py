"""Reading roles for the admin (Laravel `RolesController@GetRoles`: a 120 line method with the same query written six
times, and a total that ignored the role asked for)."""

import json

from django.db.models import Q, QuerySet

from apps.common.api import ListParams, laravel_datetime
from apps.common.search import each_word

from .models import Role, StaffMember, Subadmin, User
from .role_catalog import catalog_for, template
from .role_services import owner_ids_visible_to

SORTABLE = {"id", "name", "created_at", "updated_at"}


def role_queryset(*, user, country_id: int, include_system: bool = False) -> QuerySet:
    """The roles the user may see: their own (a staff member also their vendor's), and for an admin every role of the
    country. `include_system` adds the built-in roles (no owner: "supplier", "user"...) for an ADMIN only, so they can
    be looked at; they are never offered as a choice and nobody can change them."""
    qs = Role.objects.filter(country_id=country_id)
    owners = owner_ids_visible_to(user)
    if owners is None:  # an admin
        return qs if include_system else qs.exclude(guard_name="")
    return qs.exclude(guard_name="").filter(guard_name__in=[str(i) for i in owners])


def _full(first, last) -> str:
    return f"{first or ''} {last or ''}".strip()


def person_names(user_ids: list[int]) -> dict[str, str]:
    """The name of each person, by user id. An admin or a vendor keeps it on the user, but a staff member or a sub admin
    on their own record (the user row has no name), so those are read from there."""
    names = {str(u.pk): _full(u.first_name, u.last_name) for u in User.objects.filter(pk__in=user_ids)}
    for model in (StaffMember, Subadmin):
        for row in model.objects.filter(user_id__in=user_ids, is_deleted=False).order_by("id"):
            if not names.get(str(row.user_id)):
                names[str(row.user_id)] = _full(row.first_name, row.last_name)
    return names


def owner_ids_named(keyword: str) -> list[str]:
    """The ids of the people whose name contains the keyword (for searching roles by who created them)."""
    named = Q(first_name__icontains=keyword) | Q(last_name__icontains=keyword)
    ids: set[int] = set(User.objects.filter(named).values_list("pk", flat=True))
    for model in (StaffMember, Subadmin):
        ids |= set(model.objects.filter(named).values_list("user_id", flat=True))
    return [str(i) for i in ids]


def list_roles(
    *, user, country_id: int, params: ListParams, role_id: int | None = None, include_system: bool = False
) -> tuple[list[dict], int]:
    qs = role_queryset(user=user, country_id=country_id, include_system=include_system)
    if role_id:
        qs = qs.filter(pk=role_id)
    if params.keyword:
        qs = qs.filter(each_word(params.keyword, lambda w: Q(name__icontains=w) | Q(guard_name__in=owner_ids_named(w))))
    total = qs.count()
    if params.order_by == "createdby":
        column = "guard_name"
    elif params.order_by == "createdat":
        column = "created_at"
    else:
        column = params.order_by if params.order_by in SORTABLE else "id"
    page = list(
        qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    owners = person_names([int(r.guard_name) for r in page if r.guard_name.isdigit()])
    return [_record(r, owners, user) for r in page], total


def _permission(raw: str | None) -> list:
    try:
        data = json.loads(raw) if raw else []
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _record(role: Role, owners: dict[str, str], user) -> dict:
    return {
        "id": role.pk,
        "name": role.name,
        "guard_name": owners.get(role.guard_name, "") or ("" if role.guard_name else "System"),
        "created_by": int(role.guard_name) if role.guard_name.isdigit() else None,
        # May THIS user change or delete it? (An admin any role that has an owner; anyone else only their own.)
        "editable": bool(role.guard_name) and (user.user_type == "admin" or role.guard_name == str(user.pk)),
        "country_id": role.country_id,
        "permission": _permission(role.permission),
        "created_at": laravel_datetime(role.created_at),
        "updated_at": laravel_datetime(role.updated_at),
    }


def permission_template(user) -> list[dict]:
    """The permission checkboxes a new role starts from (the list depends on who is creating it)."""
    return template(catalog_for(user))
