"""`payment/place_order`: pays the signed-in shopper's basket and turns it into an order.

Laravel took whatever the browser said as proof of payment and trusted its own three copies of the price
calculation. What is different here (each one a hole in the old code):

- the amount charged is computed on the server from the shopper's own basket, with the same code that drew the
  checkout page (see `checkout_services`); a payment id sent by the browser (the bank-check "3D Secure" second step)
  is accepted only when Stripe says it is for THAT amount, for THIS shopper's customer and THIS basket, and is
  `succeeded`; one payment can never become two orders;
- the card must belong to the shopper's own Stripe customer (or be new). Laravel charged the customer a card ID
  pointed to, so any other shopper's saved card id was charged, and that customer was written into the
  attacker's account;
- the delivery address must be the shopper's; only products on sale, in stock, are ordered; a promo code is checked
  again and used up with the order; the shopper is locked while paying, so a double tap is one order and one charge;
- if the money was taken but the order could not be saved, the payment is refunded at once.
"""

import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone as tz
from decimal import ROUND_HALF_UP, Decimal

from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Product, ProductDescription, ProductVariant
from apps.configuration.models import GeneralSetting
from apps.locations.models import Language
from apps.notifications.models import Notification
from apps.payments.models import Payment
from apps.payments.payment_gateway import GatewayError, get_gateway
from apps.shopping import cart_services, checkout_services, promo_codes
from apps.shopping.cart_payload import php_round
from apps.shopping.identity import Owner
from apps.shopping.models import Cart, CartItem
from apps.vendors.models import Store

from . import pickup_services, stock
from .models import Order, OrderItem, OrderItemDetail

log = logging.getLogger(__name__)

MIN_CENTS = 50  # Stripe will not charge less than 50 cents
EXPIRED_CARD = "Invalid or expired payment method. Please add your card again."
INTERVALS = {1: ("day", 1), 7: ("week", 1), 14: ("week", 2), 30: ("month", 1), 60: ("month", 2), 90: ("month", 3),
             120: ("month", 4), 182: ("month", 6), 365: ("year", 1)}  # fmt: skip


class PlacementError(Exception):
    """A refusal with an English message (translated by the view)."""


@dataclass
class Outcome:
    order: Order | None = None
    requires_action: bool = False
    client_secret: str | None = None
    card_id: str = ""
    recurring: list | None = None
    is_recurring: bool = False
    cart_count: int = 0


def _pickup_code() -> str:
    for _ in range(30):
        code = f"{secrets.randbelow(10**6):06d}"
        if not Order.objects.filter(pickup_otp=code, pickup_otp_verified_at__isnull=True).exists():
            return code
    raise PlacementError("Something went wrong")


def _money(number: float):
    return Decimal(repr(php_round(number))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _cents(number: float) -> int:
    return int(_money(number) * 100)


def _recurring_interval(days: int) -> tuple[str, int]:
    return INTERVALS.get(days, ("day", max(1, days)))


def _trial_end(detail: dict, days: int) -> int:
    now = int(time.time())
    start = now
    raw = str(detail.get("start_date") or "")[:10]
    if raw:
        try:
            from datetime import datetime
            from datetime import timezone as tz

            start = int(datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=tz.utc).timestamp())
        except ValueError:
            start = now
    return max(max(start, now) + max(1, days) * 86400, now + 3600)


def place_order(user: User, **kwargs) -> Outcome:
    """Pays and records the order. If a payment was really taken (by this call, or by the shopper's bank-check second
    step) and anything then fails, the payment is refunded: the shopper is never charged without an order."""
    state: dict = {}
    try:
        return _place(user, state=state, **kwargs)
    except Exception:
        paid = state.get("paid")
        if paid:
            log.exception("order failed after payment %s: refunding", paid)
            try:
                get_gateway().refund_payment(paid)
            except GatewayError:
                log.critical("REFUND FAILED for payment %s: needs a person", paid)
        raise


def _place(
    user: User,
    *,
    state: dict,
    payment_method: str,
    payment_intent_id: str | None,
    address_id,
    self_pickup: bool,
    delivery_option: str,
    promo_code: str | None,
    save_card: bool,
    card_name: str | None,
    offers: dict[int, dict],
    only_product: int | None,
    country_id: int,
    language_id: int,
    language: str,
) -> Outcome:
    gateway = get_gateway()
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)  # this shopper's orders go one at a time
        user.refresh_from_db()
        probe = None
        if payment_intent_id:
            earlier = Order.objects.filter(user=user, payment__transaction_id=payment_intent_id).first()
            if earlier is not None:  # the same payment again (a double tap, a retry): the same order, not a second
                return _outcome(earlier, user, payment_method, offers)
            probe = gateway.read_payment(payment_intent_id)
            if _is_paid_by(probe, user):  # already charged: whatever fails from here, it is refunded
                state["paid"] = payment_intent_id

        basket = checkout_services.price(
            user,
            offers=offers,
            country_id=country_id,
            language_id=language_id,
            delivery_option=delivery_option,
            only_product=only_product,
        )
        lines = [row["cart_item"] | {"_cart": row} for row in basket.cart if row["cart_item"]["checkout"]]
        if not lines:
            raise PlacementError("Cart is empty, No cart item found.")
        address = None
        if not self_pickup:
            if address_id in (None, ""):
                raise PlacementError("The address id field is required.")
            address = checkout_services.own_address(user, address_id)
            if address is None:
                raise PlacementError("The selected address id is invalid.")
        locked = _lock_and_check_stock(lines)

        promo_off, coupon_text = 0.0, None
        if promo_code:
            description = promo_codes.find(promo_code, language_id=language_id, country_id=country_id)
            if description is None:
                raise PlacementError("Your promo code is invalid.")
            try:
                coupon = promo_codes.check(description)
            except promo_codes.PromoError as error:
                raise PlacementError(str(error)) from None
            promo_off = promo_codes.amount_off(description, coupon, basket.total)
            coupon_text = description.coupon_code
        taxes = basket.totals["taxes"]
        total_paid = php_round(php_round(basket.total - promo_off) + taxes)
        cents = _cents(total_paid)
        if cents < MIN_CENTS:
            raise PlacementError("The order total is too low to pay by card.")

        fingerprint = hashlib.sha256(
            json.dumps(
                [[x["id"], x["quantity"], x["discounted_price"]] for x in lines]
                + [cents, coupon_text, delivery_option, address.pk if address else None, bool(self_pickup)],
                default=str,
            ).encode()
        ).hexdigest()[:32]

        customer_id, card_id = _resolve_card(gateway, user, payment_method)
        intent = _pay(gateway, user, customer_id, card_id, cents, fingerprint, probe)
        if intent["requires_action"]:
            return Outcome(requires_action=True, client_secret=intent["client_secret"], cart_count=_count(user))
        state["paid"] = intent["id"]

        try:
            with transaction.atomic():
                order = _record(
                    user, lines, locked, basket, intent["id"], total_paid, promo_off, coupon_text, address, self_pickup,
                    delivery_option, offers, country_id, language_id, customer_id, card_id, gateway,
                )  # fmt: skip
        except Exception:
            log.exception("order could not be saved after payment %s", intent["id"])
            raise PlacementError("Something went wrong") from None

        if save_card or offers:
            _remember_card(gateway, customer_id, card_id, card_name, user)
        transaction.on_commit(lambda: _tell(order, user, language))
        return _outcome(order, user, card_id, offers)


def _count(user: User) -> int:
    return cart_services.count(Owner(user=user))


def _outcome(order: Order, user: User, card_id: str, offers) -> Outcome:
    details = [d for d in (json.loads(order.recurring_details) if order.recurring_details else [])]
    return Outcome(
        order=order,
        card_id=card_id,
        recurring=details,
        is_recurring=bool(offers) or bool(details),
        cart_count=_count(user),
    )


def _lock_and_check_stock(lines: list[dict]) -> dict[int, Product]:
    """The products of the order, locked, each on sale and in enough stock (Laravel checked neither).

    A product with no stock left is out of stock (the cart page says so); only a product whose stock is not
    recorded at all (empty) is treated as unlimited. A line with a variant is checked against that variant."""
    ids = sorted({x["product_id"] for x in lines})
    products = {
        p.pk: p
        for p in Product.objects.select_for_update()
        .filter(pk__in=ids, is_deleted=False, status=True, store__is_deleted=False, store__status=True)
        .order_by("pk")
    }
    variant_ids = sorted({x["product_variants"] for x in lines if x["product_variants"]})
    variants = {
        v.pk: v
        for v in ProductVariant.objects.select_for_update().filter(pk__in=variant_ids, is_deleted=0).order_by("pk")
    }
    wanted_products: dict[int, int] = {}
    wanted_variants: dict[int, int] = {}
    for x in lines:
        if x["product_id"] not in products:
            raise PlacementError("The selected product id is invalid.")
        quantity = int(x["quantity"])
        if x["product_variants"]:
            if x["product_variants"] not in variants:
                raise PlacementError("The selected product variants is invalid.")
            wanted_variants[x["product_variants"]] = wanted_variants.get(x["product_variants"], 0) + quantity
        else:
            wanted_products[x["product_id"]] = wanted_products.get(x["product_id"], 0) + quantity
    for variant_id, quantity in wanted_variants.items():
        left = variants[variant_id].quantity
        if left is not None and quantity > left:
            raise PlacementError("Product is out of stock")
    for product_id, quantity in wanted_products.items():
        product = products[product_id]
        left = product.total_quantity or product.quantity  # the same rule as the cart page's "In stock" label
        if left is not None and quantity > left:
            raise PlacementError("Product is out of stock")
    return products


def _resolve_card(gateway, user: User, payment_method: str) -> tuple[str, str]:
    """(the shopper's Stripe customer, the card), the card being theirs or new. Never somebody else's."""
    customer_id = gateway.ensure_customer(user.stripe_customer_id, user.email)
    if customer_id != user.stripe_customer_id:
        user.stripe_customer_id = customer_id
        user.save(update_fields=["stripe_customer_id"])
    found = gateway.find_card(payment_method)
    if found is None or (found["customer"] and found["customer"] != customer_id):
        raise PlacementError(EXPIRED_CARD)
    if not found["customer"]:
        gateway.attach_card(customer_id, payment_method)
    return customer_id, payment_method


def _is_paid_by(intent: dict, user: User) -> bool:
    return (
        intent["status"] == "succeeded"
        and not intent.get("refunded")
        and (intent.get("metadata") or {}).get("user") == str(user.pk)
        and bool(user.stripe_customer_id)
        and intent.get("customer") == user.stripe_customer_id
    )


def _pay(gateway, user: User, customer_id: str, card_id: str, cents: int, fingerprint: str, probe: dict | None):
    if probe is not None:
        intent, intent_id = probe, probe["id"]
        meta = intent.get("metadata") or {}
        if intent.get("refunded") or (
            intent["customer"] != customer_id
            or intent["amount"] != cents
            or intent["currency"] != "usd"
            or meta.get("user") != str(user.pk)
        ):
            raise PlacementError("Invalid PaymentIntent status")
        if meta.get("fp") != fingerprint:
            raise PlacementError("Your cart changed. Please review and pay again.")
        if intent["status"] == "requires_confirmation":
            intent = gateway.confirm_payment(intent_id)
    else:
        intent = gateway.start_payment(
            customer_id=customer_id,
            payment_method_id=card_id,
            cents=cents,
            description=f"Order {fingerprint[:8]}",
            metadata={"user": str(user.pk), "fp": fingerprint},
            key=f"order-{fingerprint}-{card_id}-{int(time.time() // 600)}",
        )
    if intent["status"] != "succeeded" and not intent["requires_action"]:
        raise PlacementError("Invalid PaymentIntent status")
    return intent


def _record(user, lines, products, basket, intent_id, total_paid, promo_off, coupon_text, address, self_pickup,
            delivery_option, offers, country_id, language_id, customer_id, card_id, gateway) -> Order:  # fmt: skip
    now = timezone.now()
    totals = basket.totals
    payment = Payment.objects.create(
        user=user, country_id=country_id, language_id=language_id, transaction_id=intent_id, amount=_money(total_paid),
        currency="usd", payment_type="card", status="succeeded", created_at=now, updated_at=now,
    )  # fmt: skip
    pickup = bool(self_pickup)
    recurring_list = [x["recurring_details"] for x in lines if x["recurring_details"]]
    order = Order.objects.create(
        user=user,
        payment=payment,
        language_id=language_id,
        country_id=country_id,
        custom_order_id=secrets.token_hex(8),
        amount=_money(totals["subtotal"]),
        discount_price=_money(totals["discounts"] + promo_off),
        estimated_tax=_money(totals["taxes"]),
        total_amount=_money(total_paid),
        delivery_fee=_money(basket.delivery_cost),
        currency="usd",
        address=address,
        is_self_pickup=1 if pickup else 0,
        status="COMPLETED",
        is_recurring=bool(recurring_list),
        recurring_details=json.dumps(recurring_list) if recurring_list else None,
        pickup_otp=_pickup_code() if pickup else None,
        pickup_otp_generated_at=now if pickup else None,
        created_at=now,
        updated_at=now,
    )
    product_gid = GeneralSetting.objects.filter(key_name="product_id").values_list("value", flat=True).first()
    stored = {c.pk: c for c in CartItem.objects.filter(pk__in=[x["id"] for x in lines])}
    for x in lines:
        qty = int(x["quantity"])
        unit, paid_unit = float(x["original_price"]), float(x["discounted_price"])
        choices = cart_services.canonical_choices(stored[x["id"]].cart_storage)
        item = OrderItem.objects.create(
            order=order,
            product_id=x["product_id"],
            custom_order_item_id=secrets.token_hex(7),
            price=_money(paid_unit * qty),
            currency="usd",
            quantity=qty,
            product_variants=str(x["product_variants"]) if x["product_variants"] else None,
            order_storage=cart_services.storage_text(choices),
            status="ordered",
            is_recurring=bool(x["recurring_details"]),
            recurring_details=json.dumps(x["recurring_details"]) if x["recurring_details"] else None,
            created_at=now,
            updated_at=now,
        )
        if x["recurring_details"]:
            _start_membership(item, x, unit, qty, customer_id, card_id, gateway, product_gid)
        OrderItemDetail.objects.create(
            order_item=item, amount=_money(unit), discount_price=_money(unit - paid_unit),
            discounted_price=_money(paid_unit * qty), quantity=qty, created_at=now, updated_at=now,
        )  # fmt: skip
        stock.deduct(x["product_id"], x["product_variants"] or None, choices, qty, country_id)
    if coupon_text:
        promo_codes.use_up(coupon_text, language_id=language_id, country_id=country_id, strict=False)
    cart_ids = {x["cart_id"] for x in lines}
    CartItem.objects.filter(pk__in=[x["id"] for x in lines]).delete()
    Cart.objects.filter(pk__in=cart_ids).delete()
    _notify_rows(order, lines, now)
    return order


def _start_membership(item, x, unit, qty, customer_id, card_id, gateway, product_gid) -> None:
    """The renewals of a membership item. A failure is logged and the order stands (as in Laravel)."""
    detail = x["recurring_details"]
    try:
        days = max(1, int(detail.get("recurrence_days") or 30))
        interval, count = _recurring_interval(days)
        kind = str(detail.get("recurring_type") or "percentage").lower()
        value = float(detail.get("recurring_value") or 0)
        off = unit * value / 100 if kind == "percentage" else value
        renewal = max(0.0, (unit - off) * qty)
        renewal += renewal * float(x.get("tax_percentage") or 0) / 100
        trial_end = _trial_end(detail, days)
        if not product_gid:
            raise GatewayError("no membership product configured")
        item.stripe_subscription_id = gateway.start_membership(
            customer_id=customer_id, payment_method_id=card_id, cents=max(MIN_CENTS, _cents(renewal)),
            nickname=f"Membership #{x['product_id']} - {detail.get('recurrence_title') or str(days) + 'd'}"[:250],
            interval=interval, count=count, trial_end=trial_end, product_id=product_gid,
        )  # fmt: skip
        item.next_billing_date = datetime.fromtimestamp(trial_end, tz=tz.utc)
        item.save(update_fields=["stripe_subscription_id", "next_billing_date"])
    except (GatewayError, ValueError, TypeError):
        log.exception("membership could not be started for order item %s", item.pk)


def _remember_card(gateway, customer_id, card_id, name, user) -> None:
    """After a paid order: the card becomes the default (and gets the name the shopper typed)."""
    try:
        if name:
            gateway.update_card(card_id, billing={"name": str(name)[:255], "email": user.email}, expiry={})
        gateway.set_default_card(customer_id, card_id)
    except GatewayError:
        log.warning("could not save the card of order for user %s", user.pk)


def _notify_rows(order: Order, lines, now) -> None:
    languages = {lang.language_code: lang for lang in Language.objects.filter(language_code__in=("en", "es"))}
    products = {
        p.pk: p for p in Product.objects.filter(pk__in={x["product_id"] for x in lines}).select_related("store")
    }
    rows = []
    texts = {
        "en": ("Order placed", "Your order #{order} has been placed.", "New order ({name}) is Placed."),
        "es": (
            "Pedido realizado",
            "Su pedido #{order} ha sido realizado.",
            "Se ha realizado un nuevo pedido ({name}).",
        ),
    }
    for code, language in languages.items():
        title, mine, theirs = texts[code]
        base = {"country_id": order.country_id, "language": language, "created_at": now, "updated_at": now}
        rows.append(Notification(**base, type="order_status", type_id=order.pk, user_id=order.user_id, title=title,
                                 data=mine.format(order=order.custom_order_id)))  # fmt: skip
        seen: set[int] = set()
        for x in lines:
            product = products[x["product_id"]]
            if product.store_id in seen:
                continue
            seen.add(product.store_id)
            name = (
                ProductDescription.objects.filter(product=product, language=language)
                .values_list("product_name", flat=True)
                .first()
            )
            rows.append(Notification(**base, type="vendor_order_status", type_id=product.pk, user_id=product.created_by,
                                     title=title, data=theirs.format(name=name or product.pk)[:255]))  # fmt: skip
    Notification.objects.bulk_create(rows)


def _tell(order: Order, user: User, language: str) -> None:
    """The e-mails of a new order, after it is saved; a mail that cannot go never undoes the order."""
    try:
        if order.is_self_pickup == 1 and order.pickup_otp:
            pickup = pickup_services.mine(user)
            to = pickup.receiver_email if pickup and "@" in (pickup.receiver_email or "") else user.email
            if to:
                send_mail(
                    f"Self pickup order {order.custom_order_id}",
                    f"Your pickup code for order {order.custom_order_id} is {order.pickup_otp}. "
                    "Show it at the store to collect your order.",
                    None, [to], fail_silently=True,
                )  # fmt: skip
        store_ids = Product.objects.filter(orderitem__order=order).values_list("store_id", flat=True).distinct()
        for email in (
            Store.objects.filter(pk__in=store_ids)
            .exclude(email__isnull=True)
            .exclude(email="")
            .values_list("email", flat=True)
        ):
            send_mail("New Products Ordered", "You have a new order on Pantheia.", None, [email], fail_silently=True)
    except Exception:  # noqa: BLE001
        log.exception("order e-mails failed for order %s", order.pk)
