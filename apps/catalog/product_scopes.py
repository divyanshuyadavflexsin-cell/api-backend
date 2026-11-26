"""Which products a signed-in panel user may see (Laravel `GetProducts`, repeated in other product screens)."""

from django.db.models import Q

from apps.vendors.models import StoreStaff


def products_visible_to(user) -> Q:
    """Admins and sub admins see every product. A staff member sees the products of the stores they work at (or
    created). A supplier sees the products of their own stores and the ones they created."""
    if user.user_type == "staff":
        staff_stores = StoreStaff.objects.filter(user=user).values("store_id")
        return Q(store_id__in=staff_stores) | Q(store__created_by=user.pk)
    if user.user_type == "supplier":
        return Q(store__created_by=user.pk) | Q(created_by=user.pk)
    if user.user_type in ("admin", "sub_admin"):
        return Q()
    return Q(pk__in=[])  # anyone else sees nothing


def stores_visible_to(user):
    """The stores a user may put products in or pick in a form: admins all, staff the stores they work at (or
    created), suppliers their own."""
    from apps.vendors.models import Store

    stores = Store.objects.filter(is_deleted=False)
    if user.user_type == "staff":
        return stores.filter(Q(store_staff__user=user) | Q(created_by=user.pk)).distinct()
    if user.user_type == "supplier":
        return stores.filter(created_by=user.pk)
    return stores if user.user_type in ("admin", "sub_admin") else stores.none()
