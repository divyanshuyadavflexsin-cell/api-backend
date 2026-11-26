"""The card gateway (Stripe). One small interface, so the rest of the code never imports Stripe and the tests use a
fake. Laravel called Stripe from controllers with a secret key read from the database on every request."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol

import stripe
from django.conf import settings
from django.utils.module_loading import import_string


class GatewayError(Exception):
    """A refusal with a message that is safe to show."""


class CardGateway(Protocol):
    def ensure_customer(self, customer_id: str | None, email: str) -> str: ...
    def create_setup_intent(self, customer_id: str) -> str: ...
    def list_cards(self, customer_id: str) -> list[dict]: ...
    def detach_card(self, customer_id: str, payment_method_id: str) -> None: ...
    def list_invoices(self, customer_id: str) -> list[dict]: ...


class StripeGateway:
    def __init__(self) -> None:
        if not settings.STRIPE_SECRET_KEY:
            raise GatewayError("Payments are not set up yet.")
        self.client = stripe.StripeClient(settings.STRIPE_SECRET_KEY)

    def ensure_customer(self, customer_id: str | None, email: str) -> str:
        """The customer's Stripe id: the saved one while it still exists there, else a new customer."""
        try:
            if customer_id:
                found = self.client.v1.customers.retrieve(customer_id)
                if not getattr(found, "deleted", False):
                    return customer_id
            return self.client.v1.customers.create(params={"email": email}).id
        except stripe.StripeError as error:
            raise _refused(error) from None

    def create_setup_intent(self, customer_id: str) -> str:
        try:
            intent = self.client.v1.setup_intents.create(
                params={"customer": customer_id, "payment_method_types": ["card"]}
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
            {
                "id": c.id,
                "brand": c.card.brand,
                "funding": c.card.funding,
                "last4": c.card.last4,
                "exp_month": c.card.exp_month,
                "exp_year": c.card.exp_year,
                "name": c.billing_details.name,
                "default": c.id == default,
            }
            for c in cards.data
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
    """What the user may read: Stripe's own message for a card or request problem, nothing for anything else."""
    if isinstance(error, stripe.InvalidRequestError) and getattr(error, "code", "") == "resource_missing":
        return GatewayError("Payment method not found.")
    return GatewayError("The payment service is not available. Please try again later.")


def get_gateway() -> CardGateway:
    return import_string(settings.PAYMENT_GATEWAY)()
