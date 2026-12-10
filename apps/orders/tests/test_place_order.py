"""Storefront Phase 4, `payment/place_order`: the money path. Every hole of the Laravel code is a test here."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.catalog.models import Product, ProductVariant
from apps.configuration.models import GeneralSetting
from apps.locations.models import Address
from apps.notifications.models import Notification
from apps.orders import placement
from apps.orders.models import Order, OrderItem, OrderItemDetail
from apps.payments.models import Payment
from apps.payments.tests.fakes import FakeGateway
from apps.promotions.models import Coupon, CouponDescription, RecurringPromo
from apps.shopping.models import Cart, CartItem
from apps.shopping.tests.conftest import call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fake_gateway(settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.customers = {}
    FakeGateway.owners = {}
    FakeGateway.intents = {}
    FakeGateway.started = []
    FakeGateway.refunds = []
    FakeGateway.memberships = []
    FakeGateway.defaults = {}
    FakeGateway.next_status = "succeeded"
    FakeGateway.decline = None
    FakeGateway.fail_membership = False


def shopper(email="me@example.com"):
    user = make_user(email, stripe_customer_id="cus_me")
    FakeGateway.customers.setdefault("cus_me", [])
    if not any(c["id"] == "pm_mine" for c in FakeGateway.customers["cus_me"]):
        FakeGateway.customers["cus_me"].append({"id": "pm_mine", "last4": "4242"})
    return user


def address_of(user):
    return Address.objects.create(
        user=user, language_id=1, country_id=1, mobile="1", full_name="A", created_at=timezone.now()
    )


def fill(user, product, quantity=2):
    client = signed_in(user)
    call(client, "post", "save-cart", {"product_id": product.pk, "quantity": quantity, "price": "1"})
    return client


def pay(client, **extra):
    return call(client, "post", "payment/place_order", {"payment_method": "pm_mine", **extra}).json()


def test_needs_a_token_and_a_card(world, seller, shop):
    assert call(APIClient(), "post", "payment/place_order", {"payment_method": "pm"}).status_code == 401
    client = signed_in(shopper())
    assert call(client, "post", "payment/place_order", {}).json()["message"] == "The payment method field is required."
    assert pay(client)["message"] == "Cart is empty, No cart item found."


def test_a_paid_order_charges_the_server_total_and_records_everything(
    world, seller, shop, django_capture_on_commit_callbacks
):
    product = make_product(world, seller, shop, price="100", tax_on_product=10, quantity=5, total_quantity=50)
    me = shopper()
    client = fill(me, product, 2)
    home = address_of(me)
    with django_capture_on_commit_callbacks(execute=True):
        body = pay(
            client, address_id=home.pk, total_amount="1.00", amount="1", price="0.01", total=1
        )  # the browser lies
    assert body["status"] is True and body["message"] == "Payment has been completed successfully!!"
    assert body["is_self_pickup"] is False and body["pickup_otp"] is None and body["cart_items_count"] == 0
    charge = FakeGateway.started[0]
    assert charge["intent"]["amount"] == 22000 and charge["pm"] == "pm_mine"  # 2 x 100, plus 10% tax
    order = Order.objects.get(pk=body["order_id"])
    assert order.custom_order_id == body["custom_order_id"] and len(order.custom_order_id) == 16
    assert (order.amount, order.estimated_tax, order.total_amount, order.address_id) == (200, 20, 220, home.pk)
    assert order.status == "COMPLETED" and order.user_id == me.pk
    payment = Payment.objects.get(pk=order.payment_id)
    assert payment.transaction_id == "pi_1" and payment.amount == 220 and payment.status == "succeeded"
    item = OrderItem.objects.get(order=order)
    assert (item.quantity, item.price, item.status, len(item.custom_order_item_id)) == (2, 200, "ordered", 14)
    assert OrderItemDetail.objects.get(order_item=item).amount == 100
    product.refresh_from_db()
    assert product.total_quantity == 48 and product.quantity == 3
    assert not Cart.objects.filter(user=me).exists() and not CartItem.objects.filter(cart__user=me).exists()
    assert Notification.objects.filter(type="order_status", user_id=me.pk).count() == 2
    assert Notification.objects.filter(type="vendor_order_status", user_id=seller.pk).count() == 2
    assert mail.outbox == [] or all("pickup" not in m.subject.lower() for m in mail.outbox)


def test_the_payment_is_the_basket_of_this_shopper_only_and_unticked_lines_stay(world, seller, shop):
    a, b = make_product(world, seller, shop, price="10"), make_product(world, seller, shop, name="B", price="20")
    me, other = shopper(), make_user("o@example.com")
    client = fill(me, a, 1)
    fill(me, b, 1)
    fill(other, make_product(world, seller, shop, name="Theirs", price="999"), 5)
    line_b = CartItem.objects.get(cart__user=me, product=b)
    assert call(client, "post", "update-cart-item", {"cart_item_id": line_b.pk, "checkout": False}).json()["status"]
    body = pay(client, address_id=address_of(me).pk)
    assert body["status"] is True and FakeGateway.started[0]["intent"]["amount"] == 1000
    assert [i.product_id for i in OrderItem.objects.all()] == [a.pk]
    assert CartItem.objects.filter(cart__user=me, product=b).exists()  # not ordered, not lost
    assert CartItem.objects.filter(cart__user=other).exists()


def test_the_delivery_address_must_be_the_shoppers_own(world, seller, shop):
    product = make_product(world, seller, shop)
    me, stranger = shopper(), make_user("s@example.com")
    client = fill(me, product, 1)
    theirs = address_of(stranger)
    assert pay(client)["message"] == "The address id field is required."
    assert pay(client, address_id=theirs.pk)["message"] == "The selected address id is invalid."
    assert pay(client, address_id="x")["status"] is False
    assert FakeGateway.started == [] and not Order.objects.exists()


def test_self_pickup_needs_no_address_makes_a_code_and_mails_it(
    world, seller, shop, django_capture_on_commit_callbacks
):
    product = make_product(world, seller, shop)
    me = shopper()
    client = fill(me, product, 1)
    with django_capture_on_commit_callbacks(execute=True):
        body = pay(client, is_self_pickup=1)
    assert body["status"] is True and body["is_self_pickup"] is True
    assert len(body["pickup_otp"]) == 6 and body["pickup_otp"].isdigit()
    sent = [m for m in mail.outbox if body["pickup_otp"] in m.body]
    assert sent and sent[0].to == [me.email]


def test_another_shoppers_card_is_never_charged_and_never_taken_over(world, seller, shop):
    product = make_product(world, seller, shop)
    me = shopper()
    FakeGateway.customers["cus_victim"] = [{"id": "pm_victim", "last4": "1111"}]
    client = fill(me, product, 1)
    home = address_of(me)
    body = call(client, "post", "payment/place_order", {"payment_method": "pm_victim", "address_id": home.pk}).json()
    assert body == {"status": False, "message": placement.EXPIRED_CARD, "code": 200}
    assert FakeGateway.started == [] and not Order.objects.exists()
    me.refresh_from_db()
    assert me.stripe_customer_id == "cus_me"  # Laravel wrote the victim's customer into the attacker's account
    ghost = call(client, "post", "payment/place_order", {"payment_method": "pm_ghost", "address_id": home.pk}).json()
    assert ghost["message"] == placement.EXPIRED_CARD


def test_a_new_card_is_attached_to_the_shoppers_own_customer(world, seller, shop):
    product = make_product(world, seller, shop)
    me = shopper()
    FakeGateway.owners = {"pm_new": ""}
    client = fill(me, product, 1)
    body = call(
        client,
        "post",
        "payment/place_order",
        {"payment_method": "pm_new", "address_id": address_of(me).pk, "save_card": True},
    ).json()
    assert body["status"] is True and FakeGateway.owners["pm_new"] == "cus_me"
    assert FakeGateway.defaults == {"cus_me": "pm_new"}


def test_a_shopper_without_a_stripe_customer_gets_one(world, seller, shop):
    product = make_product(world, seller, shop)
    me = make_user("new@example.com")
    FakeGateway.owners = {"pm_new": ""}
    client = fill(me, product, 1)
    assert call(client, "post", "payment/place_order", {"payment_method": "pm_new", "is_self_pickup": 1}).json()[
        "status"
    ]
    me.refresh_from_db()
    assert me.stripe_customer_id and FakeGateway.owners["pm_new"] == me.stripe_customer_id


def test_bank_check_two_steps_and_a_payment_cannot_be_borrowed(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)
    FakeGateway.next_status = "requires_action"
    first = pay(client, address_id=home.pk)
    assert first["requires_action"] is True and first["payment_intent_client_secret"] == "pi_1_secret"
    assert not Order.objects.exists() and CartItem.objects.filter(cart__user=me).exists()
    # a cheap payment of somebody else, or for a smaller amount, is not proof for this basket
    FakeGateway.intents["pi_cheap"] = {
        "id": "pi_cheap",
        "status": "succeeded",
        "amount": 50,
        "currency": "usd",
        "customer": "cus_me",
        "metadata": {"user": str(me.pk), "fp": "x"},
        "client_secret": "s",
        "requires_action": False,
    }
    FakeGateway.intents["pi_theirs"] = {
        **FakeGateway.intents["pi_cheap"],
        "id": "pi_theirs",
        "amount": 10000,
        "customer": "cus_other",
    }
    for stolen in ("pi_cheap", "pi_theirs"):
        refused = pay(client, address_id=home.pk, payment_intent_id=stolen)
        assert refused["status"] is False, stolen
    assert not Order.objects.exists()
    # the shopper passes the bank check in the browser: Stripe now waits for the server to confirm
    FakeGateway.intents["pi_1"].update(status="requires_confirmation", requires_action=False)
    done = pay(client, address_id=home.pk, payment_intent_id="pi_1")
    assert done["status"] is True and Order.objects.count() == 1
    assert Payment.objects.get().transaction_id == "pi_1"
    again = pay(client, address_id=home.pk, payment_intent_id="pi_1")  # the same payment again: the same order
    assert again["status"] is True and again["order_id"] == done["order_id"] and Order.objects.count() == 1


def test_a_basket_that_changed_during_the_bank_check_is_refused(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)
    FakeGateway.next_status = "requires_action"
    pay(client, address_id=home.pk)
    call(client, "post", "save-cart", {"product_id": product.pk, "quantity": 1, "price": "1"})  # now 2 units
    FakeGateway.intents["pi_1"].update(status="requires_confirmation", requires_action=False)
    body = pay(client, address_id=home.pk, payment_intent_id="pi_1")
    assert body["status"] is False and not Order.objects.exists()


def test_a_double_tap_is_one_order_and_one_charge(world, seller, shop):
    product = make_product(world, seller, shop)
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)
    assert pay(client, address_id=home.pk)["status"] is True
    assert pay(client, address_id=home.pk)["message"] == "Cart is empty, No cart item found."
    assert len(FakeGateway.started) == 1 and Order.objects.count() == 1


def test_a_declined_card_makes_no_order_and_keeps_the_cart(world, seller, shop):
    product = make_product(world, seller, shop)
    me = shopper()
    client = fill(me, product, 1)
    FakeGateway.decline = "Your card was declined."
    body = pay(client, address_id=address_of(me).pk)
    assert body == {"status": False, "message": "Your card was declined.", "code": 200}
    assert not Order.objects.exists() and CartItem.objects.filter(cart__user=me).exists()


def test_money_taken_but_order_not_saved_is_refunded_and_nothing_is_kept(world, seller, shop, monkeypatch):
    product = make_product(world, seller, shop, total_quantity=50)
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(placement.stock, "deduct", broken)
    body = pay(client, address_id=home.pk)
    assert body == {"status": False, "message": "Something went wrong", "code": 200}
    assert FakeGateway.refunds == ["pi_1"]
    assert not Order.objects.exists() and not Payment.objects.exists()
    assert CartItem.objects.filter(cart__user=me).exists()
    product.refresh_from_db()
    assert product.total_quantity == 50


def test_stock_and_availability_are_checked_before_any_charge(world, seller, shop):
    me = shopper()
    home = address_of(me)
    scarce = make_product(world, seller, shop, name="Scarce", total_quantity=3)
    client = fill(me, scarce, 2)
    Product.objects.filter(pk=scarce.pk).update(total_quantity=1)  # sold to somebody else meanwhile
    assert pay(client, address_id=home.pk)["message"] == "Product is out of stock"
    Product.objects.filter(pk=scarce.pk).update(total_quantity=50, status=False)  # taken off sale
    assert pay(client, address_id=home.pk)["message"] == "The selected product id is invalid."
    assert FakeGateway.started == [] and not Order.objects.exists()


def test_a_variant_out_of_stock_is_refused(world, seller, shop):
    me = shopper()
    product = make_product(world, seller, shop, total_quantity=50)
    variant = ProductVariant.objects.create(
        product=product, price="100", quantity=5, is_deleted=0, created_at=timezone.now()
    )
    client = signed_in(me)
    call(
        client,
        "post",
        "save-cart",
        {"product_id": product.pk, "quantity": 2, "price": "1", "product_variants": variant.pk},
    )
    ProductVariant.objects.filter(pk=variant.pk).update(quantity=1)
    assert pay(client, address_id=address_of(me).pk)["message"] == "Product is out of stock"
    assert FakeGateway.started == []


def test_a_total_below_the_card_minimum_is_refused(world, seller, shop):
    product = make_product(world, seller, shop, price="0.10")
    me = shopper()
    client = fill(me, product, 1)
    assert pay(client, address_id=address_of(me).pk)["message"] == "The order total is too low to pay by card."
    assert FakeGateway.started == []


def _coupon(code="SAVE10", value=10, recurrence="3", days=(-1, 1)):
    now = timezone.now()
    c = Coupon.objects.create(
        country_id=1,
        value=value,
        start_date=now + timedelta(days=days[0]),
        end_date=now + timedelta(days=days[1]),
        created_by=1,
    )
    rows = [
        CouponDescription.objects.create(
            coupon=c, coupon_code=code, type="percentage", recurrence=recurrence, language_id=lang, created_at=now
        )
        for lang in (1, 2)
    ]
    return rows


def test_a_promo_code_lowers_the_charge_and_is_used_up_with_the_order(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    home = address_of(me)
    rows = _coupon()
    client = fill(me, product, 1)
    body = pay(client, address_id=home.pk, promo_code="save10")
    assert body["status"] is True and FakeGateway.started[0]["intent"]["amount"] == 9000
    order = Order.objects.get()
    assert order.discount_price == 10 and order.total_amount == 90
    for row in rows:
        row.refresh_from_db()
        assert row.recurrence == "2"


def test_a_bad_promo_code_stops_the_order_before_the_charge(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    home = address_of(me)
    _coupon("OLD", days=(-5, -1))
    _coupon("USED", recurrence="0")
    client = fill(me, product, 1)
    assert pay(client, address_id=home.pk, promo_code="OLD")["message"] == "Promo code has been expired."
    assert pay(client, address_id=home.pk, promo_code="USED")["message"] == "You can not use this promo code."
    assert pay(client, address_id=home.pk, promo_code="NOPE")["message"] == "Your promo code is invalid."
    assert FakeGateway.started == [] and not Order.objects.exists()


def _membership(product, days=30):
    return RecurringPromo.objects.create(
        name="Monthly", start_date=date.today(), value=20, type="percentage", firstvalue=10, firsttype="percentage",
        recurrence="1", status="active", product_json=f"[{product.pk}]",
    )  # fmt: skip


def test_a_membership_item_starts_the_renewals_with_the_real_offer(world, seller, shop):
    GeneralSetting.objects.create(
        key_name="product_id", value="prod_members", created_at=timezone.now(), updated_at=timezone.now()
    )
    product = make_product(world, seller, shop, price="100", tax_on_product=10)
    me = shopper()
    promo = _membership(product)
    client = fill(me, product, 1)
    detail = {
        "product_id": product.pk,
        "is_recurrence": True,
        "recurring_promo_id": promo.pk,
        "recurrence_days": 30,
        "recurrence_title": "Monthly",
        "first_order_value": 100,
        "recurring_value": 100,
    }  # forged values
    body = pay(client, address_id=address_of(me).pk, is_recurring=True, recurring_details=[detail])
    assert body["status"] is True and body["is_recurring"] is True
    assert (
        FakeGateway.started[0]["intent"]["amount"] == 9900
    )  # 100 less the REAL 10% first order discount, plus 10% tax
    item = OrderItem.objects.get()
    assert item.is_recurring and item.stripe_subscription_id == "sub_1" and item.next_billing_date is not None
    member = FakeGateway.memberships[0]
    assert member["interval"] == "month" and member["count"] == 1 and member["product_id"] == "prod_members"
    assert member["cents"] == 8800  # 100 less the real 20% renewal discount, plus 10% tax
    assert Order.objects.get().is_recurring is True


def test_a_membership_that_cannot_start_does_not_undo_the_paid_order(world, seller, shop):
    GeneralSetting.objects.create(
        key_name="product_id", value="prod_members", created_at=timezone.now(), updated_at=timezone.now()
    )
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    promo = _membership(product)
    client = fill(me, product, 1)
    FakeGateway.fail_membership = True
    detail = {"product_id": product.pk, "is_recurrence": True, "recurring_promo_id": promo.pk, "recurrence_days": 30}
    body = pay(client, address_id=address_of(me).pk, is_recurring=True, recurring_details=[detail])
    assert body["status"] is True and Order.objects.count() == 1
    assert OrderItem.objects.get().stripe_subscription_id is None


def test_the_buy_now_product_only(world, seller, shop):
    a, b = make_product(world, seller, shop, price="10"), make_product(world, seller, shop, name="B", price="20")
    me = shopper()
    client = fill(me, a, 1)
    fill(me, b, 1)
    body = pay(client, address_id=address_of(me).pk, product_id=b.pk)
    assert body["status"] is True and FakeGateway.started[0]["intent"]["amount"] == 2000
    assert (
        CartItem.objects.filter(cart__user=me, product=a).exists() and not CartItem.objects.filter(product=b).exists()
    )


def test_a_sold_out_product_cannot_be_bought_zero_is_not_unlimited(world, seller, shop):
    me = shopper()
    home = address_of(me)
    sold_out = make_product(world, seller, shop, name="Gone", total_quantity=5, quantity=5)
    client = fill(me, sold_out, 1)
    Product.objects.filter(pk=sold_out.pk).update(total_quantity=0, quantity=0)  # the last unit sold meanwhile
    assert pay(client, address_id=home.pk)["message"] == "Product is out of stock"
    variant_product = make_product(world, seller, shop, name="V", total_quantity=0, quantity=0)
    variant = ProductVariant.objects.create(
        product=variant_product, price="10", quantity=5, is_deleted=0, created_at=timezone.now()
    )
    call(
        client,
        "post",
        "save-cart",
        {"product_id": variant_product.pk, "quantity": 1, "price": "1", "product_variants": variant.pk},
    )
    CartItem.objects.filter(cart__user=me, product=sold_out).delete()
    ProductVariant.objects.filter(pk=variant.pk).update(quantity=0)
    assert pay(client, address_id=home.pk)["message"] == "Product is out of stock"
    ProductVariant.objects.filter(pk=variant.pk).update(
        quantity=5
    )  # the variant has stock: the product's own 0 does not matter
    assert pay(client, address_id=home.pk)["status"] is True
    assert ProductVariant.objects.get(pk=variant.pk).quantity == 4


def test_a_payment_already_taken_is_refunded_when_the_order_cannot_be_made(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)
    FakeGateway.next_status = "requires_action"
    pay(client, address_id=home.pk)
    # the shopper's basket changed AND the payment is already charged (succeeded): the money must come back
    FakeGateway.intents["pi_1"].update(status="succeeded", requires_action=False)
    call(client, "post", "save-cart", {"product_id": product.pk, "quantity": 1, "price": "1"})
    body = pay(client, address_id=home.pk, payment_intent_id="pi_1")
    assert body["status"] is False and FakeGateway.refunds == ["pi_1"] and not Order.objects.exists()
    # a payment that was refunded cannot be used again
    FakeGateway.intents["pi_1"]["refunded"] = True
    CartItem.objects.filter(cart__user=me).update(quantity=1)
    again = pay(client, address_id=home.pk, payment_intent_id="pi_1")
    assert again["status"] is False and not Order.objects.exists() and FakeGateway.refunds == ["pi_1"]


def test_the_charge_rounds_like_the_checkout_page_does(world, seller, shop):
    product = make_product(world, seller, shop, price="10.00", tax_on_product=1.25)  # tax 0.125: half up = 0.13
    me = shopper()
    client = fill(me, product, 1)
    home = address_of(me)
    shown = call(client, "post", "checkout").json()["records"]["order_details"]["estimated_total"]
    assert shown == "10.13"
    assert pay(client, address_id=home.pk)["status"] is True and FakeGateway.started[0]["intent"]["amount"] == 1013


def test_the_order_page_shows_what_a_promo_order_really_cost(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = shopper()
    home = address_of(me)
    _coupon()
    client = fill(me, product, 1)
    body = pay(client, address_id=home.pk, promo_code="SAVE10")
    detail = call(client, "get", f"order/detail/{body['custom_order_id']}").json()
    paid = detail["payment_detail"]
    assert paid["total_amount"] == 90.0 and paid["discount_price"] == 10.0
    listed = call(client, "get", "my-orders").json()["data"][0]["order_details"]
    assert listed["estimated_total"] == 90.0 and listed["discounts"] == "10.00"


def test_a_nul_byte_in_a_code_or_an_order_id_is_not_a_server_error(world, seller, shop):
    me = shopper()
    client = fill(me, make_product(world, seller, shop), 1)
    assert call(client, "post", "apply_promo_code", {"code": "a\x00b", "subtotal": "1"}).status_code == 200
    assert call(client, "get", "order/detail/ab%00cd").status_code == 200
    assert pay(client, address_id=address_of(me).pk, promo_code="a\x00b")["status"] is False


def test_re_order_counts_products_not_items_and_pages_over_products(world, seller, shop):
    me = shopper()
    a, b = make_product(world, seller, shop, name="A"), make_product(world, seller, shop, name="B")
    for _ in range(3):
        _deliver(me, a)
    _deliver(me, b)
    client = signed_in(me)
    page1 = call(client, "get", "re-order/products", {"items_per_page": 1, "page": 1}).json()
    page2 = call(client, "get", "re-order/products", {"items_per_page": 1, "page": 2}).json()
    assert page1["total_counts"] == 2 and [p["product_name"] for p in page1["data"] + page2["data"]] == ["A", "B"]


def _deliver(user, product):
    from apps.orders.tests.test_customer_orders import place

    place(user, product, status="delivered")


def test_the_pickup_mail_is_branded_with_the_code_a_qr_picture_and_the_order(
    world, seller, shop, django_capture_on_commit_callbacks
):
    product = make_product(world, seller, shop)
    me = shopper()
    client = fill(me, product, 2)
    with django_capture_on_commit_callbacks(execute=True):
        body = pay(client, is_self_pickup=1)
    message = next(m for m in mail.outbox if m.to == [me.email])
    assert message.subject.startswith("Your pickup OTP for order ")
    html = message.alternatives[0][0]
    assert body["pickup_otp"] in html and 'src="cid:pickup-otp-qr"' in html and "Blue Shirt" in html
    assert "Total paid" in html and "Pantheia" in html
    pictures = [part for part in message.attachments if part.get_content_type() == "image/png"]
    assert len(pictures) == 1 and pictures[0]["Content-ID"] == "<pickup-otp-qr>"
    assert pictures[0].get_payload(decode=True).startswith(b"\x89PNG")


def test_each_store_gets_one_branded_new_products_mail(world, seller, shop, django_capture_on_commit_callbacks):
    shop.email = "shop@example.com"
    shop.save()
    product = make_product(world, seller, shop)
    me = shopper()
    client = fill(me, product, 1)
    with django_capture_on_commit_callbacks(execute=True):
        pay(client, is_self_pickup=1)
    sent = [m for m in mail.outbox if m.to == ["shop@example.com"]]
    assert len(sent) == 1 and sent[0].subject == "New Products Ordered"
    assert "1 new product" in sent[0].alternatives[0][0] and "Pantheia" in sent[0].alternatives[0][0]


def test_an_order_takes_only_the_lines_of_its_country_and_leaves_the_others_in_the_cart(world, seller, shop):
    india = make_product(world, seller, shop, "India Shirt", price="100", quantity=5, total_quantity=50)
    panama = make_product(world, seller, shop, "Panama Hat", price="10", quantity=5, total_quantity=50)
    panama.country_id = 2
    panama.save(update_fields=["country_id"])
    me = shopper()
    client = fill(me, india, 1)
    call(client, "post", "save-cart", {"product_id": panama.pk, "quantity": 1, "price": "1"}, HTTP_COUNTRY_ID="2")
    home = address_of(me)
    body = pay(client, address_id=home.pk)
    assert body["status"] is True and body["cart_items_count"] == 0  # the Panama line is not in the India badge
    assert [i.product_id for i in OrderItem.objects.all()] == [india.pk]
    assert Cart.objects.filter(user=me).count() == 1  # the Panama line waits for the shopper's return
