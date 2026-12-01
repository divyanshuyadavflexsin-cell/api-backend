"""A panel user's own saved cards (Laravel `get/payment_method`, `payment/setup_intent`, `payment_method/remove`).

The cards belong to the signed-in user's Stripe customer, never to an id sent in the request."""

from django.db import transaction

from apps.accounts.models import User
from apps.subscriptions.models import Subscription

from .payment_gateway import GatewayError, get_gateway


def list_cards(user: User) -> list[dict]:
    if not user.stripe_customer_id:
        return []
    return get_gateway().list_cards(user.stripe_customer_id)


def start_card_setup(user: User) -> str:
    """The client secret the browser needs to save a card. The Stripe customer is made on first use."""
    gateway = get_gateway()
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        customer_id = gateway.ensure_customer(locked.stripe_customer_id, locked.email)
        if customer_id != locked.stripe_customer_id:
            locked.stripe_customer_id = customer_id
            locked.save(update_fields=["stripe_customer_id"])
    return gateway.create_setup_intent(customer_id)


def remove_card(user: User, payment_method_id) -> None:
    card_id = str(payment_method_id or "").strip()
    if not card_id:
        raise GatewayError("The payment method field is required.")
    if not user.stripe_customer_id:
        raise GatewayError("Payment method not found.")
    get_gateway().detach_card(user.stripe_customer_id, card_id)


def _own_card(gateway, user: User, card_id: str) -> dict:
    """The card, provided it is the user's own (or not attached to anybody yet)."""
    found = gateway.find_card(card_id)
    if found is None:
        raise GatewayError("Invalid payment method.")
    if found["customer"] and found["customer"] != user.stripe_customer_id:
        raise GatewayError("Payment method does not belong to this user.")
    return found


def update_card(
    user: User, *, payment_method: str, billing: dict, expiry: dict, subscription_id: str, set_default: bool
):
    """`payment_method/update`: billing details / expiry, make it the default, and/or use it for one membership."""
    if not user.stripe_customer_id:
        raise GatewayError("Stripe customer not found for this user.")
    if not (billing or expiry or set_default or subscription_id):
        raise GatewayError("No updatable fields provided.")
    gateway = get_gateway()
    subscription = None
    if subscription_id:
        subscription = Subscription.objects.filter(stripe_subscription_id=subscription_id, user=user).first()
        if subscription is None:
            raise GatewayError("Subscription not found for this user.")
    found = _own_card(gateway, user, payment_method)
    if not found["customer"]:
        gateway.attach_card(user.stripe_customer_id, payment_method)
    updated = None
    if billing or expiry:
        details = dict(billing)
        details.setdefault("email", user.email)
        updated = gateway.update_card(payment_method, billing=details, expiry=expiry)
    if set_default or subscription is not None:
        gateway.set_default_card(user.stripe_customer_id, payment_method)
    if subscription is not None:
        gateway.set_subscription_card(subscription_id, payment_method)
        Subscription.objects.filter(pk=subscription.pk).update(payment_method=payment_method)
    return updated or {"id": payment_method}


def make_default(user: User, payment_method: str) -> None:
    """`make-default-payment-method`: the Stripe customer is made on first use; the card is attached if it is not."""
    gateway = get_gateway()
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        customer_id = gateway.ensure_customer(locked.stripe_customer_id, locked.email)
        if customer_id != locked.stripe_customer_id:
            locked.stripe_customer_id = customer_id
            locked.save(update_fields=["stripe_customer_id"])
    user.stripe_customer_id = customer_id
    found = gateway.find_card(payment_method)
    if found is None or (found["customer"] and found["customer"] != customer_id):
        raise GatewayError("Payment method not found.")
    if not found["customer"]:
        gateway.attach_card(customer_id, payment_method)
    gateway.set_default_card(customer_id, payment_method)
