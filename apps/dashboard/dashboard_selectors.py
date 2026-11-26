"""The numbers on the dashboard's first screen (Laravel `DashboardController@dashboard`).

Laravel answered every signed-in user, a vendor or a staff member too, with the totals of the whole database (every
country, every vendor's orders and payments). Here an admin or sub admin sees the selected country, and a vendor or
staff member only their own: their products, stores, staff, customers who bought from them, payments and plan.

Laravel's screen also showed made-up figures (5325 payments, 1635 products...) whenever a total was 0; that is gone."""

from datetime import datetime
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.staff_scopes import staff_users_visible_to
from apps.accounts.subadmin_scopes import subadmin_users_visible_to
from apps.catalog.models import Product
from apps.catalog.product_scopes import products_visible_to, stores_visible_to
from apps.orders.order_scopes import order_items_visible_to
from apps.orders.order_selectors import money
from apps.payments.models import Payment
from apps.payments.payment_history import vendor_of_staff
from apps.subscriptions.models import Subscription

PANEL_ADMINS = ("admin", "sub_admin")


def _membership_owner(user: User) -> User:
    """Whose payments and plan the user sees: their own, or their vendor's for a staff member."""
    return (vendor_of_staff(user) or user) if user.user_type == "staff" else user


def _payments_visible_to(user: User, country_id: int):
    if user.user_type in PANEL_ADMINS:
        return Payment.objects.filter(country_id=country_id)
    return Payment.objects.filter(user=_membership_owner(user))


def _subscriptions_visible_to(user: User, country_id: int):
    if user.user_type in PANEL_ADMINS:
        return Subscription.objects.filter(user__country_id=country_id)
    return Subscription.objects.filter(user=_membership_owner(user))


def _month_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    """The start of last month, of this month and of next month."""
    this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last = (this - timezone.timedelta(days=1)).replace(day=1)
    following = (this + timezone.timedelta(days=32)).replace(day=1)
    return last, this, following


def _customers(user: User, country_id: int, items) -> int:
    """Customers of the country for an admin; for a vendor, the people who bought from them."""
    if user.user_type in PANEL_ADMINS:
        return User.objects.filter(user_type="user", is_deleted=False, country_id=country_id).count()
    return items.values("order__user_id").distinct().count()


def summary(user: User, country_id: int) -> dict:
    items = order_items_visible_to(user, country_id)
    sold = items.exclude(status="cancelled")
    last, this, following = _month_bounds(timezone.localtime())
    payments = _payments_visible_to(user, country_id)
    subscriptions = _subscriptions_visible_to(user, country_id)

    def paid(since, until=None) -> Decimal:
        rows = payments.filter(created_at__gte=since, **({"created_at__lt": until} if until else {}))
        return rows.aggregate(total=Sum("amount"))["total"] or Decimal("0")

    return {
        "total_users": _customers(user, country_id, items),
        "total_staff": staff_users_visible_to(user, country_id).count(),
        "total_sub_admin": (
            subadmin_users_visible_to(user, country_id).count() if user.user_type in PANEL_ADMINS else 0
        ),
        "total_sales": money(sold.aggregate(total=Sum("price"))["total"] or Decimal("0")),
        "total_orders": items.values("order_id").distinct().count(),
        "total_payments": money(payments.aggregate(total=Sum("amount"))["total"] or Decimal("0")),
        "current_month_payment": money(paid(this, following)),
        "last_month_payment": money(paid(last, this)),
        "total_products": Product.objects.filter(
            products_visible_to(user), country_id=country_id, is_deleted=False
        ).count(),
        "total_stores": stores_visible_to(user).filter(country_id=country_id).count(),
        "active_subscriptions": subscriptions.filter(status="active").count(),
        "total_subscriptions": subscriptions.count(),
    }
