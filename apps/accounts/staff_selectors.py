"""Reading staff members for the admin (Laravel `StaffController@Get`: two copies of a 100 line query, a total that was
only the size of the page, and a filter that hid every switched off member so they could never be switched back on)."""

from django.db.models import Q

from apps.common.api import ListParams, laravel_datetime
from apps.common.files import profile_image_url
from apps.vendors.models import StoreAddress, StoreStaff

from .models import Role, StaffMember, User
from .people import role_id_of
from .role_selectors import person_names
from .staff_scopes import staff_users_visible_to

SORT_COLUMNS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "email": "user__email",
    "employee_position": "employee_position_name",
    "employee_position_name": "employee_position_name",
    "created_at": "created_at",
    "id": "user_id",
}


def list_staff(
    *, user, country_id: int, language_id: int, params: ListParams, staff_id: int | None = None, active: str = ""
) -> tuple[list[dict], int]:
    """One row per staff member, in the wanted language. `active` is "1" or "0" to filter, empty for everyone."""
    visible = staff_users_visible_to(user, country_id)
    members = StaffMember.objects.filter(user__in=visible, language_id=language_id, is_deleted=False).select_related(
        "user"
    )
    if staff_id:
        members = members.filter(user_id=staff_id)
    if active in ("0", "1"):
        members = members.filter(status=(active == "1"))
    if params.alphabet:
        members = members.filter(first_name__istartswith=params.alphabet)
    if params.keyword:
        members = members.filter(
            Q(first_name__icontains=params.keyword)
            | Q(last_name__icontains=params.keyword)
            | Q(mobile__icontains=params.keyword)
            | Q(user__email__icontains=params.keyword)
        )
    total = members.count()
    column = SORT_COLUMNS.get(params.order_by, "user_id")
    page = list(
        members.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
            params.offset : params.offset + params.per_page
        ]
    )
    return _records(page, language_id), total


def _records(page: list[StaffMember], language_id: int) -> list[dict]:
    user_ids = [m.user_id for m in page]
    stores: dict[int, list[tuple[int, str]]] = {}
    links = list(StoreStaff.objects.filter(user_id__in=user_ids, store__is_deleted=False).order_by("id"))
    names = {
        a.store_id: a.store_name
        for a in StoreAddress.objects.filter(store_id__in={link.store_id for link in links}, language_id=language_id)
    }
    for link in links:
        stores.setdefault(link.user_id, []).append((link.store_id, names.get(link.store_id) or ""))
    roles = dict(Role.objects.filter(pk__in={p for m in page if (p := role_id_of(m))}).values_list("pk", "name"))
    creators = {u.pk: u for u in User.objects.filter(pk__in={m.created_by for m in page if m.created_by})}
    names = person_names([m.created_by for m in page if m.created_by])
    out = []
    for m in page:
        position = role_id_of(m)
        boss = creators.get(m.created_by or 0)
        out.append(
            {
                "id": m.user_id,
                "staff_id": m.pk,
                "user_id": m.user_id,
                "first_name": m.first_name,
                "last_name": m.last_name,
                "email": m.user.email,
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
                "status": 1 if m.status else 0,
                "store_id": [sid for sid, _ in stores.get(m.user_id, [])],
                "store_name": [name for _, name in stores.get(m.user_id, []) if name],
                "created_by": names.get(str(m.created_by), "") if boss else "",
                "created_by_email": boss.email if boss else None,
                "created_at": laravel_datetime(m.created_at),
            }
        )
    return out
