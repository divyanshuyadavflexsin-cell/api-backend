"""Which order items a signed-in panel user may see and change.

Laravel's orders list had no check at all: every signed-in user (a vendor, a staff member) listed every order of every
country, with the customer's address. Here an admin or sub admin sees the items of the selected country, and a vendor
or staff member only the items of products they may manage (`products_visible_to`)."""

from django.db.models import QuerySet

from apps.catalog.models import Product
from apps.catalog.product_scopes import products_visible_to

from .models import OrderItem


def order_items_visible_to(user, country_id: int) -> QuerySet:
    items = OrderItem.objects.filter(product__country_id=country_id, order__is_deleted=False)
    if user.user_type in ("admin", "sub_admin"):
        return items
    if user.user_type in ("staff", "supplier"):
        mine = Product.objects.filter(products_visible_to(user)).values("id")
        return items.filter(product_id__in=mine)
    return items.none()
