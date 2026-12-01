from django.db.models import Q

from .models import PromoCode


def promo_codes_visible_to(user):
    """Admins and sub admins see every promo code, everyone else only the ones they made (Laravel did the same)."""
    qs = PromoCode.objects.all()
    return qs if user.user_type in ("admin", "sub_admin") else qs.filter(Q(user_id=user.pk))
