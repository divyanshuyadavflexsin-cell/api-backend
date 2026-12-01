"""Reading sub admins for the admin (Laravel `SubAdminController@Listing`: one 100 column query written twice and a
`dd()` in the error branch that printed the exception to whoever called)."""

from django.db.models import Q

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import profile_image_url

from .models import Role, Subadmin, User
from .people import role_id_of
from .role_selectors import person_names
from .subadmin_scopes import subadmin_users_visible_to

SORT_COLUMNS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "email": "user__email",
    "employee_position": "employee_position_name",
    "employee_position_name": "employee_position_name",
    "created_at": "created_at",
    "id": "user_id",
    "subadmins.id": "id",
}


def list_subadmins(
    *, user, country_id: int, language_id: int, params: ListParams, user_id: int | None = None
) -> tuple[list[dict], int]:
    visible = subadmin_users_visible_to(user, country_id)
    rows = Subadmin.objects.filter(user__in=visible, language_id=language_id, is_deleted=False).select_related("user")
    if user_id:
        rows = rows.filter(user_id=user_id)
    if params.alphabet:
        rows = rows.filter(first_name__istartswith=params.alphabet)
    if params.keyword:
        rows = rows.filter(
            Q(first_name__icontains=params.keyword)
            | Q(last_name__icontains=params.keyword)
            | Q(user__email__icontains=params.keyword)
        )
    total = rows.count()
    column = SORT_COLUMNS.get(params.order_by, "id")
    page = list(
        rows.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    roles = dict(Role.objects.filter(pk__in={p for m in page if (p := role_id_of(m))}).values_list("pk", "name"))
    boss_ids = [m.created_by for m in page if m.created_by]
    bosses = {u.pk: u for u in User.objects.filter(pk__in=boss_ids)}
    names = person_names(boss_ids)
    return [_record(m, roles, bosses, names) for m in page], total


def _record(m: Subadmin, roles: dict[int, str], bosses: dict[int, User], names: dict[str, str]) -> dict:
    position = role_id_of(m)
    boss = bosses.get(m.created_by or 0)
    return {
        "id": m.user_id,
        "subadmin_id": m.pk,
        "user_id": m.user_id,
        "email": m.user.email,
        "user_type": m.user.user_type,
        "first_name": m.first_name,
        "last_name": m.last_name,
        "image_name": m.image_name,
        "dir_name": m.dir_name,
        "image_url": profile_image_url(m.image_name, m.dir_name),
        "calling_code": m.calling_code,
        "mobile": m.mobile,
        "employee_position": position,
        "employee_position_name": m.employee_position_name or "",
        "role_name": roles.get(position, "") if position else "",
        "dob": m.dob.isoformat() if m.dob else None,
        "gender": m.gender,
        "ID_number": m.ID_number,
        "ID_type": m.ID_type,
        "country": m.country,
        "state": m.state,
        "city": m.city,
        "township": m.township,
        "neighborhood": m.neighborhood,
        "address_1": m.address_1,
        "address_2": m.address_2,
        "status": 1 if m.user.status else 0,  # 0: switched off
        "subadmin_status": 1 if m.subadmin_status else 0,  # 0: saved as a draft, not finished
        "created_by": names.get(str(m.created_by), "") if boss else "",
        "created_by_email": boss.email if boss else None,
        "created_at": laravel_datetime(m.created_at),
    }
