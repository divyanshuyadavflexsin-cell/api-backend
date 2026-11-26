"""A vendor's payment history: the invoices of their membership (Laravel `SubscriptionPlan@getPaymentHistory`).

Laravel took a `user_id` from the request, so any signed-in user could read any vendor's invoices (names, plans,
amounts and the links to the invoice PDFs). Here the history is the signed-in user's own (a staff member sees their
vendor's), and only an admin or sub admin may ask for a vendor's by id."""

from apps.accounts.models import StaffMember, User
from apps.subscriptions.models import Subscription
from apps.vendors.models import Store, StoreStaff
from apps.vendors.vendor_scopes import vendors_visible_to

from .payment_gateway import get_gateway


class HistoryError(ValueError):
    """A refusal with a message that is safe to show."""


def vendor_of_staff(staff: User) -> User | None:
    """The vendor a staff member works for: who created them, else the owner of a store they work at."""
    member = StaffMember.objects.filter(user=staff, is_deleted=False).order_by("-id").first()
    owners = [int(member.created_by)] if member and str(member.created_by or "").isdigit() else []
    stores = StoreStaff.objects.filter(user=staff).values("store_id")
    owners += list(
        Store.objects.filter(pk__in=stores, is_deleted=False).order_by("-id").values_list("created_by", flat=True)
    )
    return User.objects.filter(pk__in=owners, user_type="supplier", is_deleted=False).first() if owners else None


def whose_history(actor: User, country_id: int, asked_id) -> User:
    if str(asked_id or "").isdigit() and int(asked_id) != actor.pk:
        if actor.user_type not in ("admin", "sub_admin"):
            raise HistoryError("User not found.")
        found = vendors_visible_to(actor, country_id).filter(pk=int(asked_id)).first()
        if found is None:
            raise HistoryError("User not found.")
        return found
    if actor.user_type == "staff":
        return vendor_of_staff(actor) or actor
    return actor


def _customer_id(user: User) -> str | None:
    if user.stripe_customer_id:
        return user.stripe_customer_id
    return (
        Subscription.objects.filter(user=user)
        .exclude(stripe_customer_id="")
        .order_by("-id")
        .values_list("stripe_customer_id", flat=True)
        .first()
    )


def payment_history(actor: User, country_id: int, asked_id=None, *, page: int, per_page: int) -> dict:
    """One page of invoices from Stripe; without a Stripe customer, the subscriptions saved here."""
    user = whose_history(actor, country_id, asked_id)
    customer_id = _customer_id(user)
    if customer_id:
        rows = get_gateway().list_invoices(customer_id)
    else:
        rows = [_from_subscription(s) for s in Subscription.objects.filter(user=user).order_by("-id")]
    start = (page - 1) * per_page
    return {"records": rows[start : start + per_page], "total": len(rows), "user_id": user.pk}


def _from_subscription(s: Subscription) -> dict:
    return {
        "invoice_id": None,
        "transaction_id": s.stripe_subscription_id,
        "subscription_id": s.stripe_subscription_id,
        "amount": f"{s.plan_amount:.2f}",
        "currency": s.plan_amount_currency,
        "status": s.status,
        "plan_nickname": s.plan_nickname,
        "plan_interval": s.plan_interval,
        "invoice_url": None,
        "invoice_pdf": None,
        "paid_at": s.plan_period_start.strftime("%Y-%m-%d %H:%M:%S") if s.plan_period_start else None,
        "created_at": s.created_at.strftime("%Y-%m-%d %H:%M:%S") if s.created_at else None,
    }
