"""Which vendors a user may see and decide on.

Laravel gave the vendor list to anyone with the role management permission, and let anyone with the route change the
status of ANY user by id. Here only an admin or sub admin sees and decides on the vendors of the selected country."""

from django.db.models import QuerySet

from apps.accounts.models import User


def vendors_visible_to(user, country_id: int) -> QuerySet:
    vendors = User.objects.filter(user_type="supplier", is_deleted=False, country_id=country_id)
    return vendors if user.user_type in ("admin", "sub_admin") else vendors.none()
