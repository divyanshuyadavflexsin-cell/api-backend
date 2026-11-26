"""The vendor list (Laravel `UserController@getVendors`): one row per vendor with the latest business details and the
name of the role the vendor holds. Used by Vendor Role Assign now and by the vendor list screen later."""

from django.db.models import OuterRef, Q, QuerySet, Subquery

from apps.accounts.models import Role
from apps.common.api import ListParams

from .models import UserBusinessDetail
from .vendor_scopes import vendors_visible_to

# the sort keys the screens send -> the column they sort by
SORT_COLUMNS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "email": "email",
    "created_at": "created_at",
    "business_name": "business_name",
    "store_name": "store_name",
}


def vendor_queryset(*, user, country_id: int) -> QuerySet:
    latest = UserBusinessDetail.objects.filter(user=OuterRef("pk")).order_by("-id")  # Laravel took MAX(id) per user
    return (
        vendors_visible_to(user, country_id)
        .annotate(
            business_name=Subquery(latest.values("business_name")[:1]),
            store_name=Subquery(latest.values("store_name")[:1]),
            role_name=Subquery(Role.objects.filter(pk=OuterRef("role")).values("name")[:1]),
        )
        .order_by()
    )


def list_vendors(*, user, country_id: int, params: ListParams, status: str = "") -> tuple[list[dict], int]:
    qs = vendor_queryset(user=user, country_id=country_id)
    if status in ("0", "1", "2", "3"):  # inactive, pending, approved, disapproved
        qs = qs.filter(status=int(status))
    if params.alphabet:
        qs = qs.filter(first_name__istartswith=params.alphabet)
    if params.keyword:
        qs = qs.filter(
            Q(first_name__icontains=params.keyword)
            | Q(last_name__icontains=params.keyword)
            | Q(email__icontains=params.keyword)
            | Q(business_name__icontains=params.keyword)
            | Q(store_name__icontains=params.keyword)
        )
    total = qs.count()
    column = SORT_COLUMNS.get(params.order_by, "id")
    rows = qs.order_by(f"{'-' if params.descending else ''}{column}", "-id")[
        params.offset : params.offset + params.per_page
    ]
    return [_record(v) for v in rows], total


def _record(vendor) -> dict:
    return {
        "id": vendor.pk,
        "first_name": vendor.first_name,
        "last_name": vendor.last_name,
        "email": vendor.email,
        "status": vendor.status,
        "vendor_application_status": vendor.vendor_application_status,
        "role_id": vendor.role,
        "role_name": vendor.role_name,
        "business_name": vendor.business_name,
        "store_name": vendor.store_name,
    }
