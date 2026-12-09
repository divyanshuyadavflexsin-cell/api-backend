"""The card gateway (Stripe). One small interface, so the rest of the code never imports Stripe and the tests use a
fake. Laravel called Stripe from controllers with a secret key read from the database on every request."""

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol

import stripe
from django.conf import settings
from django.utils.module_loading import import_string

log = logging.getLogger(__name__)


class GatewayError(Exception):
    """A refusal with a message that is safe to show."""


class CardGateway(Protocol):
    def ensure_customer(self, customer_id: str | None, email: str) -> str: ...
    def create_setup_intent(self, customer_id: str) -> str: ...
    def list_cards(self, customer_id: str) -> list[dict]: ...
    def detach_card(self, customer_id: str, payment_method_id: str) -> None: ...
    def list_invoices(self, customer_id: str) -> list[dict]: ...
    def find_card(self, payment_method_id: str) -> dict | None: ...
    def attach_card(self, customer_id: str, payment_method_id: str) -> None: ...
    def update_card(self, payment_method_id: str, *, billing: dict, expiry: dict) -> dict: ...
    def set_default_card(self, customer_id: str, payment_method_id: str) -> None: ...
    def set_subscription_card(self, subscription_id: str, payment_method_id: str) -> None: ...
    def charge_of(self, payment_intent_id: str) -> dict | None: ...
    def start_payment(
        self, *, customer_id: str, payment_method_id: str, cents: int, description: str, metadata: dict, key: str
    ) -> dict: ...
    def read_payment(self, payment_intent_id: str) -> dict: ...
    def confirm_payment(self, payment_intent_id: str) -> dict: ...
    def refund_payment(self, payment_intent_id: str) -> None: ...
    def start_membership(
        self,
        *,
        customer_id: str,
        payment_method_id: str,
        cents: int,
        nickname: str,
        interval: str,
        count: int,
        trial_end: int,
        product_id: str,
    ) -> str: ...
    def read_subscription(self, subscription_id: str) -> dict | None: ...
    def delay_subscription(self, subscription_id: str, next_ts: int) -> None: ...
    def cancel_subscription(self, subscription_id: str) -> None: ...
    def list_plans(self, product_id: str, *, active_only: bool) -> list[dict]: ...
    def create_plan(self, *, product_id: str, cents: int, interval: str, count: int, nickname: str) -> dict: ...
    def update_plan(self, plan_id: str, *, nickname: str, active: bool) -> dict: ...
    def read_plan(self, plan_id: str) -> dict | None: ...
    def start_plan_subscription(self, *, customer_id: str, plan_id: str, payment_method_id: str) -> dict: ...
    def read_plan_subscription(self, subscription_id: str) -> dict | None: ...
    def switch_plan_now(self, subscription_id: str, *, plan_id: str, payment_method_id: str) -> dict: ...
    def schedule_plan_change(self, subscription_id: str, plan_id: str) -> str: ...
    def release_plan_schedule(self, schedule_id: str) -> None: ...
    def change_membership(
        self,
        subscription_id: str,
        *,
        payment_method_id: str,
        interval: str,
        count: int,
        nickname: str,
        old_quantity: int,
        new_quantity: int,
    ) -> dict | None: ...


class StripeGateway:
    def __init__(self) -> None:
        if not settings.STRIPE_SECRET_KEY:
            raise GatewayError("Payments are not set up yet.")
        self.client = stripe.StripeClient(settings.STRIPE_SECRET_KEY)

    def ensure_customer(self, customer_id: str | None, email: str) -> str:
        """The customer's Stripe id: the saved one while it still exists there, else a new customer.

        A saved id Stripe no longer has (deleted on the Stripe side, or left over from a different Stripe account or
        mode, e.g. a key rotation) is not a gateway failure: treated the same way `find_card` treats a missing card,
        so a shopper's payment never jams forever on a stale id saved before."""
        try:
            if customer_id:
                try:
                    found = self.client.v1.customers.retrieve(customer_id)
                    if not getattr(found, "deleted", False):
                        return customer_id
                except stripe.InvalidRequestError as error:
                    if getattr(error, "code", "") != "resource_missing":
                        raise
                    log.warning("Stripe customer %s is gone; making a new one", customer_id)
            return self.client.v1.customers.create(params={"email": email}).id
        except stripe.StripeError as error:
            raise _refused(error) from None

    def create_setup_intent(self, customer_id: str) -> str:
        try:
            # Stripe now manages the payment methods from the Dashboard (payment_method_types is refused); with
            # redirects off only the methods the card form can complete are offered
            intent = self.client.v1.setup_intents.create(
                params={
                    "customer": customer_id,
                    "automatic_payment_methods": {"enabled": True, "allow_redirects": "never"},
                }
            )
        except stripe.StripeError as error:
            raise _refused(error) from None
        return intent.client_secret

    def list_cards(self, customer_id: str) -> list[dict]:
        try:
            default = self.client.v1.customers.retrieve(customer_id).invoice_settings.default_payment_method
            cards = self.client.v1.payment_methods.list(params={"customer": customer_id, "type": "card"})
        except stripe.StripeError as error:
            raise _refused(error) from None
        return [
            {**_card_view(c), "default": c.id == default, "default_payment_method": c.id == default} for c in cards.data
        ]

    def list_invoices(self, customer_id: str) -> list[dict]:
        """The customer's invoices, newest first (at most MAX_INVOICES)."""
        try:
            page = self.client.v1.invoices.list(params={"customer": customer_id, "limit": 100})
            invoices = []
            for invoice in page.auto_paging_iter():
                invoices.append(_invoice(invoice))
                if len(invoices) >= MAX_INVOICES:
                    break
        except stripe.StripeError as error:
            raise _refused(error) from None
        return invoices

    def detach_card(self, customer_id: str, payment_method_id: str) -> None:
        """Removes a card, but only one that belongs to this customer (Laravel detached any id it was given)."""
        try:
            card = self.client.v1.payment_methods.retrieve(payment_method_id)
            if card.customer != customer_id:
                raise GatewayError("Payment method not found.")
            self.client.v1.payment_methods.detach(payment_method_id)
        except stripe.StripeError as error:
            raise _refused(error) from None

    def find_card(self, payment_method_id: str) -> dict | None:
        """{id, customer} of a card, or None when Stripe has no such card."""
        try:
            card = self.client.v1.payment_methods.retrieve(payment_method_id)
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return None
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None
        return {"id": card.id, "customer": card.customer}

    def attach_card(self, customer_id: str, payment_method_id: str) -> None:
        try:
            self.client.v1.payment_methods.attach(payment_method_id, params={"customer": customer_id})
        except stripe.StripeError as error:
            raise _refused(error) from None

    def update_card(self, payment_method_id: str, *, billing: dict, expiry: dict) -> dict:
        """Changes the billing details and/or the expiry of a card; returns the card as Stripe now has it."""
        params: dict = {}
        if billing:
            address = {
                key: billing[key]
                for key in ("city", "state", "country", "postal_code", "line1", "line2")
                if billing.get(key)
            }
            details = {key: billing[key] for key in ("name", "phone", "email") if billing.get(key)}
            if address:
                details["address"] = address
            params["billing_details"] = details
        if expiry:
            params["card"] = expiry
        try:
            updated = self.client.v1.payment_methods.update(payment_method_id, params=params)
        except stripe.StripeError as error:
            raise _refused(error) from None
        return _card_view(updated)

    def set_default_card(self, customer_id: str, payment_method_id: str) -> None:
        try:
            self.client.v1.customers.update(
                customer_id, params={"invoice_settings": {"default_payment_method": payment_method_id}}
            )
        except stripe.StripeError as error:
            raise _refused(error) from None

    def charge_of(self, payment_intent_id: str) -> dict | None:
        """The card charge behind a payment (the order page shows the card): a trimmed copy of Stripe's charge."""
        try:
            intent = self.client.v1.payment_intents.retrieve(payment_intent_id, params={"expand": ["latest_charge"]})
        except stripe.StripeError as error:
            raise _refused(error) from None
        charge = getattr(intent, "latest_charge", None)
        if charge is None or isinstance(charge, str):
            return None
        details = getattr(charge, "payment_method_details", None)
        card = getattr(details, "card", None)
        return {
            "id": charge.id,
            "amount": charge.amount,
            "currency": charge.currency,
            "status": charge.status,
            "created": charge.created,
            "paid": charge.paid,
            "receipt_url": getattr(charge, "receipt_url", None),
            "payment_method": getattr(charge, "payment_method", None),
            "payment_method_details": {
                "type": getattr(details, "type", None),
                "card": {
                    key: getattr(card, key, None)
                    for key in ("brand", "last4", "exp_month", "exp_year", "funding", "country")
                }
                if card
                else None,
            },
            "billing_details": {"name": getattr(getattr(charge, "billing_details", None), "name", None)},
        }

    # ---- paying an order (Phase 4) ----

    def start_payment(
        self, *, customer_id: str, payment_method_id: str, cents: int, description: str, metadata: dict, key: str
    ) -> dict:
        """Charges the card now (manual confirmation, so a bank check, "3D Secure", can be asked for).

        Same reason as `create_setup_intent`: the Dashboard may have redirect-based payment methods turned on, and
        Stripe then refuses to confirm a PaymentIntent with no `return_url` unless redirects are turned off here too
        (traced live: every `place_order` failed on this, not on the card)."""
        try:
            intent = self.client.v1.payment_intents.create(
                params={
                    "amount": cents,
                    "currency": "usd",
                    "customer": customer_id,
                    "payment_method": payment_method_id,
                    "description": description,
                    "metadata": metadata,
                    "confirm": True,
                    "off_session": False,
                    # Stripe's current API refuses `confirmation_method` and `payment_method_types`; payment methods
                    # come from the Dashboard, and redirects are turned off here (no return_url is ever given).
                    "automatic_payment_methods": {"enabled": True, "allow_redirects": "never"},
                },
                options={"idempotency_key": key},
            )
        except stripe.CardError as error:
            raise GatewayError(error.user_message or "Your card was declined.") from None
        except stripe.StripeError as error:
            raise _refused(error) from None
        return _intent_view(intent)

    def read_payment(self, payment_intent_id: str) -> dict:
        try:
            intent = self.client.v1.payment_intents.retrieve(payment_intent_id, params={"expand": ["latest_charge"]})
        except stripe.StripeError as error:
            raise _refused(error) from None
        view = _intent_view(intent)
        charge = getattr(intent, "latest_charge", None)
        view["refunded"] = bool(
            charge is not None
            and not isinstance(charge, str)
            and (charge.refunded or (charge.amount_refunded or 0) > 0)
        )
        return view

    def confirm_payment(self, payment_intent_id: str) -> dict:
        try:
            intent = self.client.v1.payment_intents.retrieve(payment_intent_id)
            # With automatic confirmation the browser's bank check already completes the payment; only an intent
            # still waiting for confirmation is confirmed here.
            if intent.status == "requires_confirmation":
                intent = self.client.v1.payment_intents.confirm(payment_intent_id)
            return _intent_view(intent)
        except stripe.CardError as error:
            raise GatewayError(error.user_message or "Your card was declined.") from None
        except stripe.StripeError as error:
            raise _refused(error) from None

    def refund_payment(self, payment_intent_id: str) -> None:
        try:
            self.client.v1.refunds.create(params={"payment_intent": payment_intent_id})
        except stripe.StripeError as error:
            raise _refused(error) from None

    def start_membership(
        self, *, customer_id: str, payment_method_id: str, cents: int, nickname: str, interval: str, count: int,
        trial_end: int, product_id: str,
    ) -> str:  # fmt: skip
        """The renewals of a membership: a price and a subscription whose first charge is deferred to `trial_end`
        (the first order was already paid by the payment above). Returns the subscription id."""
        try:
            price = self.client.v1.prices.create(
                params={
                    "unit_amount": cents,
                    "currency": "usd",
                    "recurring": {"interval": interval, "interval_count": count},
                    "product": product_id,
                    "nickname": nickname,
                }
            )
            subscription = self.client.v1.subscriptions.create(
                params={
                    "customer": customer_id,
                    "items": [{"price": price.id}],
                    "default_payment_method": payment_method_id,
                    "trial_end": trial_end,
                    "proration_behavior": "none",
                }
            )
        except stripe.StripeError as error:
            raise _refused(error) from None
        return subscription.id

    def read_subscription(self, subscription_id: str) -> dict | None:
        """{status, next_billing_ts} of a membership, or None when Stripe no longer has it.

        The next charge is the end of the trial while it is trialing (a deferred first charge, or a skipped one), else
        the end of the current period. Stripe moved that field from the subscription to its items between versions."""
        try:
            found = self.client.v1.subscriptions.retrieve(subscription_id)
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return None
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None
        next_ts = _next_billing_ts(found)
        return {"status": found.status, "next_billing_ts": next_ts}

    def set_subscription_card(self, subscription_id: str, payment_method_id: str) -> None:
        try:
            self.client.v1.subscriptions.update(subscription_id, params={"default_payment_method": payment_method_id})
        except stripe.StripeError as error:
            raise _refused(error) from None

    # ---- the shopper manages a membership (Phase 5) ----

    def delay_subscription(self, subscription_id: str, next_ts: int) -> None:
        """Moves the next charge to `next_ts` (a skipped cycle). Nothing is charged or credited for the change."""
        try:
            self.client.v1.subscriptions.update(
                subscription_id, params={"trial_end": next_ts, "proration_behavior": "none"}
            )
        except stripe.StripeError as error:
            raise _refused(error) from None

    def cancel_subscription(self, subscription_id: str) -> None:
        try:
            self.client.v1.subscriptions.cancel(subscription_id)
        except stripe.StripeError as error:
            raise _refused(error) from None

    def change_membership(
        self, subscription_id: str, *, payment_method_id: str, interval: str, count: int, nickname: str,
        old_quantity: int, new_quantity: int,
    ) -> dict | None:  # fmt: skip
        """Gives a membership a new cycle, quantity and card. The next charge stays on the date already shown (the new
        cycle applies after it). Returns {status, next_billing_ts} of the membership as it was, or None when Stripe
        no longer has it or it is closed."""
        try:
            found = self.client.v1.subscriptions.retrieve(subscription_id)
            if found.status in ("canceled", "incomplete_expired"):
                return None
            item = found.items.data[0]
            unit = item.price.unit_amount
            if new_quantity != old_quantity:  # the renewal amount was set for the old quantity: rescale it per unit
                unit = max(MIN_CENTS, round(unit / max(1, old_quantity) * new_quantity))
            product = item.price.product
            price = self.client.v1.prices.create(
                params={
                    "unit_amount": unit,
                    "currency": item.price.currency,
                    "recurring": {"interval": interval, "interval_count": count},
                    "product": product if isinstance(product, str) else product.id,
                    "nickname": nickname,
                }
            )
            next_ts = _next_billing_ts(found)
            params: dict = {
                "default_payment_method": payment_method_id,
                "items": [{"id": item.id, "price": price.id}],
                "proration_behavior": "none",
            }
            if next_ts and next_ts > int(datetime.now(tz=timezone.utc).timestamp()):
                params["trial_end"] = next_ts  # changing the cycle would otherwise restart it and charge now
            self.client.v1.subscriptions.update(subscription_id, params=params)
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return None
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None
        return {"status": found.status, "next_billing_ts": next_ts}

    def list_plans(self, product_id: str, *, active_only: bool) -> list[dict]:
        """The membership plans: the prices of the one membership product (newest first)."""
        params: dict = {"product": product_id, "limit": 100}
        if active_only:
            params["active"] = True
        try:
            return [_plan_view(price) for price in self.client.v1.prices.list(params=params).auto_paging_iter()]
        except stripe.StripeError as error:
            raise _refused(error) from None

    def create_plan(self, *, product_id: str, cents: int, interval: str, count: int, nickname: str) -> dict:
        try:
            price = self.client.v1.prices.create(
                params={
                    "unit_amount": cents,
                    "currency": "usd",
                    "recurring": {"interval": interval, "interval_count": count},
                    "product": product_id,
                    "nickname": nickname,
                }
            )
        except stripe.StripeError as error:
            raise _refused(error) from None
        return _plan_view(price)

    def update_plan(self, plan_id: str, *, nickname: str, active: bool) -> dict:
        """Stripe lets only the name and the active flag of a price change (not its amount or cycle)."""
        try:
            price = self.client.v1.prices.update(plan_id, params={"nickname": nickname, "active": active})
        except stripe.StripeError as error:
            raise _refused(error) from None
        return _plan_view(price)

    # ---- a vendor's membership plan (Laravel `SubscriptionPlan@subscription` and friends) ----

    def read_plan(self, plan_id: str) -> dict | None:
        try:
            return _plan_view(self.client.v1.prices.retrieve(plan_id))
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return None
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None

    def start_plan_subscription(self, *, customer_id: str, plan_id: str, payment_method_id: str) -> dict:
        """The first charge happens now; a card that is declined or needs extra checking creates nothing."""
        try:
            found = self.client.v1.subscriptions.create(
                params={
                    "customer": customer_id,
                    "items": [{"price": plan_id}],
                    "default_payment_method": payment_method_id,
                    "payment_behavior": "error_if_incomplete",
                }
            )
        except stripe.StripeError as error:
            raise _plan_refused(error) from None
        return _plan_subscription_view(found)

    def read_plan_subscription(self, subscription_id: str) -> dict | None:
        try:
            return _plan_subscription_view(self.client.v1.subscriptions.retrieve(subscription_id))
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return None
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None

    def switch_plan_now(self, subscription_id: str, *, plan_id: str, payment_method_id: str) -> dict:
        """An upgrade: the new plan starts today. What is left of the paid time on the old plan is credited, and the
        new plan's price less that credit is charged now (Stripe counts the unused time by the second)."""
        try:
            found = self.client.v1.subscriptions.retrieve(subscription_id)
            item = found.items.data[0]
            updated = self.client.v1.subscriptions.update(
                subscription_id,
                params={
                    "items": [{"id": item.id, "price": plan_id}],
                    "billing_cycle_anchor": {"type": "now"},  # this API version wants an object, not "now"
                    "proration_behavior": "create_prorations",
                    "payment_behavior": "error_if_incomplete",
                    "default_payment_method": payment_method_id,
                },
            )
        except stripe.StripeError as error:
            raise _plan_refused(error) from None
        return _plan_subscription_view(updated)

    def schedule_plan_change(self, subscription_id: str, plan_id: str) -> str:
        """A downgrade: the current plan runs to the end of the paid period, then the new one takes over. A schedule
        (not a note of ours) makes Stripe itself renew at the new price. Returns the schedule's id."""
        try:
            found = self.client.v1.subscriptions.retrieve(subscription_id)
            view = _plan_subscription_view(found)
            every = self.client.v1.prices.retrieve(plan_id).recurring  # how long the new plan's first period lasts
            schedule = self.client.v1.subscription_schedules.create(params={"from_subscription": subscription_id})
            self.client.v1.subscription_schedules.update(
                schedule.id,
                params={
                    "end_behavior": "release",
                    "phases": [
                        {
                            "items": [{"price": view["plan"]["id"]}],
                            "start_date": view["period_start"],
                            "end_date": view["period_end"],
                        },
                        {
                            "items": [{"price": plan_id}],
                            # one period of the new plan (this API version has `duration`, not `iterations`)
                            "duration": {"interval": every.interval, "interval_count": every.interval_count},
                        },
                    ],
                },
            )
        except stripe.StripeError as error:
            raise _plan_refused(error) from None
        return schedule.id

    def release_plan_schedule(self, schedule_id: str) -> None:
        """Takes a planned change away: the subscription goes on as it is."""
        try:
            self.client.v1.subscription_schedules.release(schedule_id)
        except stripe.InvalidRequestError as error:
            if getattr(error, "code", "") == "resource_missing":
                return  # already gone: nothing is planned any more
            raise _refused(error) from None
        except stripe.StripeError as error:
            raise _refused(error) from None


def _plan_refused(error: stripe.StripeError) -> GatewayError:
    """A card that is declined says so (Stripe's message is meant for the person); anything else stays generic."""
    if isinstance(error, stripe.CardError):
        return GatewayError(getattr(error, "user_message", None) or "Your card was declined.")
    if isinstance(error, stripe.InvalidRequestError) and "requires_action" in str(error).lower():
        return GatewayError("This card needs extra verification. Please use another card.")
    return _refused(error)


def _plan_subscription_view(found) -> dict:
    """A membership as the app needs it: its plan, the paid period, the card and any planned change."""
    first = (_dig(found, "items", "data") or [None])[0]
    start = _dig(found, "current_period_start") or _dig(first, "current_period_start")
    end = _dig(found, "current_period_end") or _dig(first, "current_period_end")
    method = getattr(found, "default_payment_method", None)
    schedule = getattr(found, "schedule", None)
    return {
        "id": found.id,
        "status": found.status,
        "customer": found.customer if isinstance(found.customer, str) else getattr(found.customer, "id", None),
        "plan": _plan_view(first.price),
        "period_start": int(start) if start else None,
        "period_end": int(end) if end else None,
        "payment_method": method if isinstance(method, str) or method is None else method.id,
        "schedule": schedule if isinstance(schedule, str) or schedule is None else schedule.id,
    }


def _plan_view(price) -> dict:
    recurring = getattr(price, "recurring", None)
    return {
        "id": price.id,
        "nickname": price.nickname or "",
        "unit_amount": price.unit_amount,
        "currency": price.currency,
        "active": bool(price.active),
        "recurring": {
            "interval": getattr(recurring, "interval", None),
            "interval_count": getattr(recurring, "interval_count", 1) or 1,
        },
    }


MIN_CENTS = 50  # the smallest amount Stripe charges


def _next_billing_ts(found) -> int | None:
    """The next charge: the end of the trial while it is trialing (a deferred first charge, or a skipped one), else
    the end of the current period. Stripe moved that field from the subscription to its items between versions."""
    if found.status == "trialing" and getattr(found, "trial_end", None):
        return int(found.trial_end)
    first = (_dig(found, "items", "data") or [None])[0]
    end = _dig(found, "current_period_end") or _dig(first, "current_period_end")
    return int(end) if end else None


def _plain(value) -> dict:
    """Stripe's metadata is a `StripeObject`, which `dict()` refuses; tests and callers may also pass a plain dict."""
    if value is None:
        return {}
    to_dict = getattr(value, "to_dict", None)
    return dict(to_dict() if callable(to_dict) else value)


def _intent_view(i) -> dict:
    """What the order code needs of a payment: its id, state, amount, owner and, for a bank check, the secret."""
    next_action = getattr(i, "next_action", None)
    return {
        "id": i.id,
        "status": i.status,
        "amount": i.amount,
        "currency": i.currency,
        "customer": getattr(i, "customer", None),
        "metadata": _plain(getattr(i, "metadata", None)),
        "client_secret": getattr(i, "client_secret", None),
        "requires_action": i.status == "requires_action" and getattr(next_action, "type", None) == "use_stripe_sdk",
    }


def _card_view(c) -> dict:
    """A card in both shapes the apps read: Stripe's own (`card.last4`, `billing_details`: the storefront) and the
    flat one (`last4`, `name`: the admin panel)."""
    billing = c.billing_details
    address = getattr(billing, "address", None)
    return {
        "id": c.id,
        "object": "payment_method",
        "type": getattr(c, "type", "card"),
        "created": getattr(c, "created", None),
        "customer": getattr(c, "customer", None),
        "billing_details": {
            "name": billing.name,
            "email": getattr(billing, "email", None),
            "phone": getattr(billing, "phone", None),
            "address": {
                key: getattr(address, key, None)
                for key in ("city", "country", "line1", "line2", "postal_code", "state")
            }
            if address
            else None,
        },
        "card": {
            "brand": c.card.brand,
            "country": getattr(c.card, "country", None),
            "funding": c.card.funding,
            "last4": c.card.last4,
            "exp_month": c.card.exp_month,
            "exp_year": c.card.exp_year,
        },
        "brand": c.card.brand,
        "funding": c.card.funding,
        "last4": c.card.last4,
        "exp_month": c.card.exp_month,
        "exp_year": c.card.exp_year,
        "name": billing.name,
    }


def _dig(obj, *path):
    """obj.a.b.c, or None when any step is missing (Stripe moves invoice fields between API versions)."""
    for name in path:
        obj = getattr(obj, name, None)
        if obj is None:
            return None
    return obj


def _day(timestamp) -> str | None:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if timestamp else None


MAX_INVOICES = 500


def _invoice(i) -> dict:
    line = (_dig(i, "lines", "data") or [None])[0]
    return {
        "invoice_id": i.id,
        "transaction_id": _dig(i, "payment_intent") or _dig(i, "charge"),
        "subscription_id": _dig(i, "subscription") or _dig(i, "parent", "subscription_details", "subscription"),
        "amount": f"{Decimal(i.amount_paid or 0) / 100:.2f}",
        "currency": i.currency,
        "status": i.status,
        "plan_nickname": _dig(line, "description") or _dig(line, "price", "nickname"),
        "plan_interval": _dig(line, "price", "recurring", "interval")
        or _dig(line, "pricing", "price_details", "recurring", "interval"),
        "invoice_url": _dig(i, "hosted_invoice_url"),
        "invoice_pdf": _dig(i, "invoice_pdf"),
        "paid_at": _day(_dig(i, "status_transitions", "paid_at")),
        "created_at": _day(i.created),
    }


def _refused(error: stripe.StripeError) -> GatewayError:
    """What the user may read: Stripe's own message for a card or request problem, nothing for anything else.

    The real reason (auth, permissions, network, rate limit, ...) is never safe to show a shopper, but it must not be
    lost either: log it here, once, for every caller, so a silent "payment service not available" is diagnosable from
    the server log instead of only from Stripe's own dashboard."""
    log.error(
        "Stripe refused a call: %s: %s (code=%s, request_id=%s)",
        type(error).__name__,
        error.user_message or str(error),
        getattr(error, "code", None),
        getattr(error, "request_id", None),
    )
    if isinstance(error, stripe.InvalidRequestError) and getattr(error, "code", "") == "resource_missing":
        return GatewayError("Payment method not found.")
    return GatewayError("The payment service is not available. Please try again later.")


def get_gateway() -> CardGateway:
    return import_string(settings.PAYMENT_GATEWAY)()
