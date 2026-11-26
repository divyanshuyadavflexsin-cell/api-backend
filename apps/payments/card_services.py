"""A panel user's own saved cards (Laravel `get/payment_method`, `payment/setup_intent`, `payment_method/remove`).

The cards belong to the signed-in user's Stripe customer, never to an id sent in the request."""

from django.db import transaction

from apps.accounts.models import User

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
