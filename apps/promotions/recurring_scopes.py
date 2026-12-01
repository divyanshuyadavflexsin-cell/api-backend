from .models import RecurringPromo


def recurring_promos_visible_to(user):
    """Admins and sub admins manage every recurring promo, everyone else only their own."""
    qs = RecurringPromo.objects.all()
    return qs if user.user_type in ("admin", "sub_admin") else qs.filter(user_id=user.pk)
