"""Which customers a user may see and change.

Laravel listed, changed, switched off and DELETED users by id for anyone who could reach the route, whatever kind of
user the id belonged to (an admin's too). Here only customers (user type "user") of the selected country, and only for
an admin or sub admin: a vendor sees the customers who bought from them on the vendor screens, never everyone."""

from django.db.models import QuerySet

from .models import User


def customers_visible_to(user, country_id: int) -> QuerySet:
    customers = User.objects.filter(user_type="user", is_deleted=False, country_id=country_id)
    return customers if user.user_type in ("admin", "sub_admin") else customers.none()
