"""Which sub admins a user may see and manage: those of the country, but never themselves.

Laravel left the signed-in sub admin out of the list, and then let them be changed or deleted by id from elsewhere."""

from django.db.models import QuerySet

from .models import User


def subadmin_users_visible_to(user, country_id: int) -> QuerySet:
    return User.objects.filter(user_type="sub_admin", is_deleted=False, country_id=country_id).exclude(pk=user.pk)
