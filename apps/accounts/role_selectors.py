"""Reading roles for the admin (Laravel `RolesController@GetRoles`: a 120 line method with the same query written six
times, and a total that ignored the role asked for)."""

import json

from django.db.models import Q, QuerySet

from apps.common.api import ListParams, laravel_datetime

from .models import Role, User
from .role_catalog import catalog_for, template
from .role_services import owner_ids_visible_to

SORTABLE = {"id", "name", "created_at", "updated_at"}


def role_queryset(*, user, country_id: int) -> QuerySet:
    qs = Role.objects.filter(country_id=country_id).exclude(guard_name="")
    owners = owner_ids_visible_to(user)
    return qs if owners is None else qs.filter(guard_name__in=[str(i) for i in owners])


def list_roles(*, user, country_id: int, params: ListParams, role_id: int | None = None) -> tuple[list[dict], int]:
    qs = role_queryset(user=user, country_id=country_id)
    if role_id:
        qs = qs.filter(pk=role_id)
    if params.keyword:
        owner_matches = [
            str(pk) for pk in User.objects.filter(first_name__icontains=params.keyword).values_list("pk", flat=True)
        ]
        qs = qs.filter(Q(name__icontains=params.keyword) | Q(guard_name__in=owner_matches))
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
    owners = {
        str(u.pk): f"{u.first_name or ''} {u.last_name or ''}".strip()
        for u in User.objects.filter(pk__in=[int(r.guard_name) for r in page if r.guard_name.isdigit()])
    }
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
        "guard_name": owners.get(role.guard_name, ""),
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
