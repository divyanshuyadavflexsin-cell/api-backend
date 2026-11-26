"""Which staff a user may see and manage (Laravel matched them with comma separated id lists and a six branch query).

An admin or sub admin sees every staff member of the country. A vendor sees the staff they created. A staff member
sees the staff they created and those their own creator made (their colleagues)."""

from django.db.models import QuerySet

from .models import StaffMember, User


def staff_users_visible_to(user, country_id: int) -> QuerySet:
    users = User.objects.filter(user_type="staff", is_deleted=False, country_id=country_id)
    if user.user_type in ("admin", "sub_admin"):
        return users
    creators = {user.pk}
    if user.user_type == "staff":
        boss = StaffMember.objects.filter(user=user).values_list("created_by", flat=True).first()
        if boss:
            creators.add(int(boss))
    elif user.user_type != "supplier":
        return users.none()
    mine = StaffMember.objects.filter(created_by__in=creators, is_deleted=False).values("user_id")
    return users.filter(pk__in=mine)
