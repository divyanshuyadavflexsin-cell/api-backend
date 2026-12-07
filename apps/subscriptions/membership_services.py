"""A vendor's own membership: choose a plan, change it, cancel it (Laravel `SubscriptionPlan@subscription`,
`updateSubscription`, `cancelSubscription`, `getCurrentSubscription`, `subscriptionList`, `getUpcomingPlan`).

Who may do what (Laravel let any signed-in user cancel any Stripe subscription whose id they knew):
- the membership belongs to a vendor. Only the vendor changes or cancels it, and only their own;
- a staff member sees their vendor's membership but cannot change it;
- an admin has no membership; an admin (or sub admin) only reads the vendors' subscriptions of their country.

Changing plan, by the monthly price of the two plans:
- up: the new plan starts today; the unused time of the old one is credited and the rest is charged now;
- down (or the same price): the paid period is kept; the new plan takes over when it ends, and until then the
  vendor can still change their mind."""

import logging
from datetime import datetime
from datetime import timezone as tz
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.common.api import ListParams, laravel_datetime
from apps.payments import card_services
from apps.payments.payment_gateway import GatewayError, get_gateway
from apps.payments.payment_history import vendor_of_staff
from apps.vendors.models import UserBusinessDetail
from apps.vendors.vendor_scopes import vendors_visible_to

from . import plan_services
from .models import Subscription

logger = logging.getLogger(__name__)

SORTABLE = {"id", "plan_nickname", "plan_period_start", "plan_period_end", "status"}
ENDED = ("canceled", "cancelled", "incomplete_expired")


class MembershipError(GatewayError):
    """A refusal with a message that is safe to show."""


# ---------------------------------------------------------------- who


def owner_of(user: User) -> User | None:
    """Whose membership this person looks at: their own (vendor), or their vendor's (staff). Others have none."""
    if user.user_type == "vendor":
        return user
    if user.user_type == "staff":
        return vendor_of_staff(user)
    return None


def _only_the_vendor(user: User) -> None:
    if user.user_type != "vendor":
        raise MembershipError(
            "Only the vendor can change the membership."
            if user.user_type == "staff"
            else "Only a vendor has a membership."
        )


# ---------------------------------------------------------------- money


def monthly_cents(unit_cents: int, interval: str | None, count: int) -> Decimal:
    """What a plan costs per month, so a weekly plan and a yearly one can be compared."""
    per_month = {"day": Decimal(30), "week": Decimal(52) / 12, "month": Decimal(1), "year": Decimal(1) / 12}
    return Decimal(unit_cents) * per_month.get(interval or "month", Decimal(1)) / max(1, count)


def _row_monthly(row: Subscription) -> Decimal:
    return monthly_cents(int(row.plan_amount * 100), row.plan_interval, row.plan_interval_count or 1)


def _plan_monthly(plan: dict) -> Decimal:
    recurring = plan["recurring"]
    return monthly_cents(plan["unit_amount"], recurring["interval"], recurring["interval_count"])


def _credit_cents(row: Subscription, now: datetime) -> tuple[int, int, int]:
    """(credit, days left, days in the period): the unused part of what was paid, counted by the second like Stripe."""
    total = (row.plan_period_end - row.plan_period_start).total_seconds()
    left = max(0.0, (row.plan_period_end - now).total_seconds())
    if total <= 0 or left <= 0:
        return 0, 0, 0
    credit = int((Decimal(int(row.plan_amount * 100)) * Decimal(left) / Decimal(total)).to_integral_value())
    return credit, int(-(-left // 86400)), int(round(total / 86400))


# ---------------------------------------------------------------- reading


def _chosen_plan(plan_id: str) -> dict:
    """A plan a vendor may pick: one of the active plans of the membership product."""
    for plan in plan_services.list_plans(active_only=True):
        if plan["id"] == plan_id:
            return plan
    raise MembershipError("Plan not found.")


def _active_row(owner: User) -> Subscription | None:
    return (
        Subscription.objects.filter(user=owner, status="active")
        .exclude(stripe_subscription_id="")
        .order_by("-id")
        .first()
    )


def _apply(row: Subscription, found: dict, now: datetime) -> None:
    """Copies what the provider holds (plan, paid period, state) onto our row."""
    plan = found["plan"]
    row.stripe_plan_id = plan["id"]
    row.plan_nickname = plan["nickname"]
    row.plan_amount = Decimal(plan["unit_amount"]) / 100
    row.plan_amount_currency = plan["currency"]
    row.plan_interval = plan["recurring"]["interval"]
    row.plan_interval_count = plan["recurring"]["interval_count"]
    if found["period_start"] and found["period_end"]:
        row.plan_period_start = datetime.fromtimestamp(found["period_start"], tz=tz.utc)
        row.plan_period_end = datetime.fromtimestamp(found["period_end"], tz=tz.utc)
    row.status = "cancelled" if found["status"] in ENDED else found["status"]
    if not found["schedule"]:  # the planned change has happened (or was taken away)
        _clear_pending(row)
    row.updated_at = now


def _clear_pending(row: Subscription) -> None:
    row.pending_plan_id = row.pending_stripe_plan_id = row.pending_plan_nickname = None
    row.pending_plan_amount = row.pending_plan_interval = None
    row.stripe_schedule_id = None
    row.scheduled_change_at = None


def _sync(row: Subscription) -> Subscription:
    """Once the paid period is over, the provider has renewed it (and applied a planned change): take that over.
    A provider that cannot be reached leaves the row as it was (reading a list must not fail for that)."""
    now = timezone.now()
    if row.status != "active" or row.plan_period_end > now:
        return row
    try:
        found = get_gateway().read_plan_subscription(row.stripe_subscription_id)
    except GatewayError:
        logger.warning("subscription %s could not be refreshed", row.pk)
        return row
    if found is None:
        row.status, row.updated_at = "cancelled", now
        _clear_pending(row)
    else:
        _apply(row, found, now)
    row.save()
    if row.status != "active":
        _end_user(row.user)
    else:
        _start_user(row.user, row, on_trial=False)
    return row


def _start_user(user: User, row: Subscription, *, on_trial: bool) -> None:
    User.objects.filter(pk=user.pk).update(
        on_trial=on_trial,
        subscription_start_at=row.plan_period_start,
        subscription_end_at=row.plan_period_end,
        subscription_status=True,
        active_subscription=row,
    )


def _end_user(user: User) -> None:
    User.objects.filter(pk=user.pk).update(
        subscription_status=False, subscription_end_at=timezone.now(), active_subscription=None
    )


def _card_details(rows: list[Subscription]) -> dict[str, dict]:
    """{card id: card} of the customers in these rows (one Stripe call each)."""
    cards: dict[str, dict] = {}
    gateway = get_gateway()
    for customer in {r.stripe_customer_id for r in rows if r.stripe_customer_id}:
        try:
            for card in gateway.list_cards(customer):
                cards[card["id"]] = card
        except GatewayError:
            continue
    return cards


def _view(row: Subscription, cards: dict, stores: dict, *, with_owner: bool = False) -> dict:
    card = cards.get(row.payment_method or "")
    data = {
        "id": row.pk,
        "user_id": row.user_id,
        "payment_method": row.payment_method,
        "stripe_subscription_id": row.stripe_subscription_id,
        "stripe_plan_id": row.stripe_plan_id,
        "plan_nickname": row.plan_nickname,
        "plan_amount": f"{row.plan_amount:.2f}",
        "plan_amount_currency": row.plan_amount_currency,
        "plan_interval": row.plan_interval,
        "plan_interval_count": row.plan_interval_count,
        "payer_email": row.payer_email,
        "plan_period_start": laravel_datetime(row.plan_period_start),
        "plan_period_end": laravel_datetime(row.plan_period_end),
        "status": row.status,
        "pending_plan_id": row.pending_plan_id,
        "pending_plan_nickname": row.pending_plan_nickname,
        "pending_plan_amount": None if row.pending_plan_amount is None else f"{row.pending_plan_amount:.2f}",
        "pending_plan_interval": row.pending_plan_interval,
        "payment_method_detail": (
            {"id": card["id"], "card": card.get("card") or {"brand": card.get("brand"), "last4": card.get("last4")}}
            if card
            else None
        ),
        "store_name": stores.get(row.user_id),
    }
    if with_owner:
        data["vendor_email"] = row.user.email if row.user else None
    return data


def _stores(user_ids) -> dict[int, str | None]:
    names: dict[int, str | None] = {}
    for user_id, name in (
        UserBusinessDetail.objects.filter(user_id__in=user_ids).order_by("id").values_list("user_id", "store_name")
    ):
        names.setdefault(user_id, name)
    return names


def current(actor: User) -> dict:
    """The membership the person sees: their vendor's (or their own), and what is planned for the end of it."""
    owner = owner_of(actor)
    row = _active_row(owner) if owner else None
    if row is None:
        return {"data": None, "pending_plan": None, "owner": owner}
    row = _sync(row)
    if row.status != "active":
        return {"data": None, "pending_plan": None, "owner": owner}
    row.user = owner
    data = _view(row, _card_details([row]), _stores([owner.pk]))
    pending = (
        {
            "plan_id": row.pending_plan_id,
            "plan_nickname": row.pending_plan_nickname,
            "plan_amount": f"{row.pending_plan_amount:.2f}",
            "plan_interval": row.pending_plan_interval,
            "activates_at": laravel_datetime(row.plan_period_end),
        }
        if row.pending_plan_id
        else None
    )
    owner.refresh_from_db()
    return {"data": data, "pending_plan": pending, "owner": owner}


def upcoming(actor: User) -> dict | None:
    found = current(actor)
    row, pending = found["data"], found["pending_plan"]
    if not row or not pending:
        return None
    return {
        "current_plan": {
            "plan_id": row["stripe_plan_id"],
            "plan_nickname": row["plan_nickname"],
            "plan_amount": row["plan_amount"],
            "plan_interval": row["plan_interval"],
            "expires_at": row["plan_period_end"],
        },
        "upcoming_plan": pending,
        "store_name": row["store_name"],
    }


def list_subscriptions(actor: User, country_id: int, params: ListParams) -> dict:
    """A vendor's (or their staff's) own subscriptions; an admin or sub admin reads those of the country's vendors."""
    if actor.user_type in ("admin", "sub_admin"):
        rows = Subscription.objects.filter(user__in=vendors_visible_to(actor, country_id))
        with_owner = True
    else:
        owner = owner_of(actor)
        rows = Subscription.objects.filter(user=owner) if owner else Subscription.objects.none()
        with_owner = False
    if params.alphabet:
        rows = rows.filter(plan_nickname__istartswith=params.alphabet)
    if params.keyword:
        rows = rows.filter(
            Q(plan_interval__icontains=params.keyword)
            | Q(plan_nickname__icontains=params.keyword)
            | Q(stripe_plan_id__icontains=params.keyword)
        )
    order = params.order_by if params.order_by in SORTABLE else "id"
    rows = rows.select_related("user").order_by(f"-{order}" if params.descending else order, "-id")
    total = rows.count()
    page = [_sync(r) for r in rows[params.offset : params.offset + params.per_page]]
    cards = _card_details(page)
    stores = _stores({r.user_id for r in page})
    active = None
    if not with_owner and (owner := owner_of(actor)):
        mine = _active_row(owner)
        active = _view(mine, cards or _card_details([mine]), stores) if mine else None
    return {"records": [_view(r, cards, stores, with_owner=with_owner) for r in page], "total": total, "active": active}


def preview(actor: User, plan_id: str) -> dict:
    """What choosing this plan would do and cost, before the vendor confirms."""
    owner = owner_of(actor)
    if owner is None:
        raise MembershipError("Only a vendor has a membership.")
    plan = _chosen_plan(plan_id)
    row = _active_row(owner)
    row = _sync(row) if row else None
    new_amount = plan["unit_amount"]
    base = {"new_plan": plan["nickname"], "new_amount": new_amount, "credit": 0, "days_left": 0, "days_total": 0}
    if row is None or row.status != "active":
        return {**base, "action": "subscribe", "due_now": new_amount, "starts_at": None}
    if row.stripe_plan_id == plan["id"]:
        return {**base, "action": "same", "due_now": 0, "starts_at": None}
    if _plan_monthly(plan) > _row_monthly(row):
        credit, left, total = _credit_cents(row, timezone.now())
        return {
            **base,
            "action": "upgrade",
            "credit": credit,
            "days_left": left,
            "days_total": total,
            "due_now": max(0, new_amount - credit),
            "starts_at": None,
        }
    return {**base, "action": "downgrade", "due_now": 0, "starts_at": laravel_datetime(row.plan_period_end)}


# ---------------------------------------------------------------- changing


def subscribe(user: User, plan_id: str, payment_method_id: str) -> str:
    """Choose a plan with a saved card: a new membership, or a change of the one the vendor has."""
    _only_the_vendor(user)
    plan_id, payment_method_id = str(plan_id or "").strip(), str(payment_method_id or "").strip()
    if not plan_id:
        raise MembershipError("The plan id field is required.")
    if not payment_method_id:
        raise MembershipError("The payment method field is required.")
    plan = _chosen_plan(plan_id)
    gateway = get_gateway()
    card = card_services.own_card(gateway, user, payment_method_id)
    with transaction.atomic():
        owner = User.objects.select_for_update().get(pk=user.pk)  # two clicks must not make two memberships
        customer = card["customer"] or gateway.ensure_customer(owner.stripe_customer_id, owner.email)
        if not card["customer"]:
            gateway.attach_card(customer, payment_method_id)
        if customer != owner.stripe_customer_id:
            owner.stripe_customer_id = customer
            owner.save(update_fields=["stripe_customer_id"])
        gateway.set_default_card(customer, payment_method_id)
        row = _active_row(owner)
        row = _sync(row) if row else None
        if row is not None and row.status == "active":
            return _change(owner, row, plan, payment_method_id)
        return _start(owner, plan, customer, payment_method_id)


def _start(owner: User, plan: dict, customer: str, payment_method_id: str) -> str:
    found = get_gateway().start_plan_subscription(
        customer_id=customer, plan_id=plan["id"], payment_method_id=payment_method_id
    )
    now = timezone.now()
    row = Subscription(
        user=owner,
        payment_method=payment_method_id,
        stripe_subscription_id=found["id"],
        stripe_customer_id=customer,
        payer_email=owner.email,
        plan_period_start=now,
        plan_period_end=now,
        created_at=now,
    )
    _apply(row, found, now)
    row.save()
    _start_user(owner, row, on_trial=True)  # as Laravel set it when the first plan is taken
    return "Subscription created successfully."


def _change(owner: User, row: Subscription, plan: dict, payment_method_id: str) -> str:
    gateway = get_gateway()
    now = timezone.now()
    same = row.stripe_plan_id == plan["id"]
    if same and not row.pending_plan_id:
        return "You are already on this plan."
    if same or _plan_monthly(plan) > _row_monthly(row):
        if row.stripe_schedule_id:  # a planned change would stop the plan being switched now
            gateway.release_plan_schedule(row.stripe_schedule_id)
            row.stripe_schedule_id = None
        if same:  # the vendor went back to the plan they have: the planned change is dropped
            _clear_pending(row)
            row.updated_at = now
            row.save()
            return "The planned plan change was cancelled."
        found = gateway.switch_plan_now(
            row.stripe_subscription_id, plan_id=plan["id"], payment_method_id=payment_method_id
        )
        row.payment_method = payment_method_id
        _clear_pending(row)
        _apply(row, found, now)
        row.save()
        _start_user(owner, row, on_trial=False)
        return "Subscription updated successfully."
    if row.pending_plan_id == plan["id"]:
        return "This plan change is already planned."
    if row.stripe_schedule_id:
        gateway.release_plan_schedule(row.stripe_schedule_id)
    gateway.set_subscription_card(row.stripe_subscription_id, payment_method_id)
    row.stripe_schedule_id = gateway.schedule_plan_change(row.stripe_subscription_id, plan["id"])
    row.payment_method = payment_method_id
    row.pending_plan_id = row.pending_stripe_plan_id = plan["id"]
    row.pending_plan_nickname = plan["nickname"]
    row.pending_plan_amount = Decimal(plan["unit_amount"]) / 100
    row.pending_plan_interval = plan["recurring"]["interval"]
    row.scheduled_change_at = row.plan_period_end
    row.updated_at = now
    row.save()
    return "Plan downgrade scheduled. It will activate after your current subscription period ends."


def cancel_pending_change(user: User) -> str:
    _only_the_vendor(user)
    with transaction.atomic():
        owner = User.objects.select_for_update().get(pk=user.pk)
        row = _active_row(owner)
        if row is None or not row.pending_plan_id:
            raise MembershipError("There is no planned plan change.")
        if row.stripe_schedule_id:
            get_gateway().release_plan_schedule(row.stripe_schedule_id)
        _clear_pending(row)
        row.updated_at = timezone.now()
        row.save()
    return "The planned plan change was cancelled."


def cancel(user: User, stripe_subscription_id: str) -> str:
    """End the membership now. It must be the signed-in vendor's own (the id comes from the request)."""
    _only_the_vendor(user)
    wanted = str(stripe_subscription_id or "").strip()
    if not wanted:
        raise MembershipError("The subscription id field is required.")
    with transaction.atomic():
        owner = User.objects.select_for_update().get(pk=user.pk)
        row = Subscription.objects.filter(user=owner, stripe_subscription_id=wanted, status="active").first()
        if row is None:
            raise MembershipError("Subscription not found.")
        get_gateway().cancel_subscription(wanted)
        row.status, row.updated_at = "cancelled", timezone.now()
        _clear_pending(row)
        row.save()
        _end_user(owner)
    return "Subscription cancelled successfully."
