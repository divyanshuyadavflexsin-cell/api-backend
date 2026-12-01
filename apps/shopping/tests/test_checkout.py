"""Storefront Phase 4, checkout / payment preview / promo code."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.configuration.models import AppSetting
from apps.locations.models import Address, AddressAvailability
from apps.orders.models import SelfPickup
from apps.payments.tests.fakes import FakeGateway
from apps.promotions.models import Coupon, CouponDescription
from apps.shopping.models import Cart, CartItem

from .conftest import GUEST_A, call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fake_gateway(settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.customers = {}
    FakeGateway.owners = {}


def fill(user, product, quantity=2):
    client = signed_in(user)
    call(client, "post", "save-cart", {"product_id": product.pk, "quantity": quantity, "price": "1"})
    return client


def address(user, **fields):
    return Address.objects.create(
        user=user,
        language_id=1,
        country_id=1,
        mobile="9999999999",
        full_name="Ann",
        address="1 Road",
        is_default=True,
        created_at=timezone.now(),
        **fields,
    )


def coupon(code="SAVE10", value=10, kind="percentage", recurrence="unlimited", days=(-1, 1), country=1):
    now = timezone.now()
    c = Coupon.objects.create(
        country_id=country,
        value=value,
        start_date=now + timedelta(days=days[0]),
        end_date=now + timedelta(days=days[1]),
        created_by=1,
    )
    rows = [
        CouponDescription.objects.create(
            coupon=c, coupon_code=code, type=kind, recurrence=recurrence, language_id=lang, created_at=now
        )
        for lang in (1, 2)
    ]
    return c, rows


def test_checkout_needs_a_token_and_prices_only_the_shoppers_own_cart(world, seller, shop):
    product = make_product(world, seller, shop, price="100", tax_on_product=10)
    me, other = make_user("a@example.com"), make_user("b@example.com")
    client = fill(me, product, 2)
    fill(other, make_product(world, seller, shop, name="Other", price="5"), 1)
    address(me)
    address(other, city="Elsewhere")
    assert call(APIClient(), "post", "checkout").status_code == 401
    body = call(client, "post", "checkout").json()
    assert body["status"] is True
    details = body["records"]["order_details"]
    assert (
        details["sub_total"] == "200.00" and details["tax_value"] == "20.00" and details["estimated_total"] == "220.00"
    )
    assert details["delivery"] == "free" and details["items_quantity"] == 2
    assert [c["cart_item"]["product_id"] for c in body["records"]["cart"]] == [product.pk]
    assert [a["user_id"] for a in body["records"]["address"]] == [me.pk]
    assert "customer_also_viewed" not in body["records"]


def test_checkout_adds_express_delivery_and_can_buy_one_product(world, seller, shop):
    AppSetting.objects.create(id=1, express_delivery_cost="7.50", updated_at=timezone.now())
    a, b = make_product(world, seller, shop, price="100"), make_product(world, seller, shop, name="B", price="10")
    me = make_user()
    client = fill(me, a, 1)
    fill(me, b, 3)
    express = call(client, "post", "checkout", {"delivery_option": "express_delivery"}).json()["records"]
    assert express["order_details"]["delivery"] == "7.50"
    assert express["order_details"]["estimated_total"] == "137.50"
    one = call(client, "post", "checkout", {"product_id": b.pk}).json()["records"]
    assert [c["cart_item"]["product_id"] for c in one["cart"]] == [b.pk] and one["order_details"][
        "sub_total"
    ] == "30.00"


def test_checkout_takes_a_guest_cart_into_the_account_and_ignores_a_bad_guest_id(world, seller, shop):
    product = make_product(world, seller, shop)
    call(
        APIClient(), "post", "save-cart", {"product_id": product.pk, "quantity": 1, "price": "1", "unique_id": GUEST_A}
    )
    me = make_user()
    client = signed_in(me)
    call(client, "post", "checkout", {"unique_id": "x' OR 1=1"})
    assert not Cart.objects.filter(user=me).exists()
    body = call(client, "post", "checkout", {"unique_id": GUEST_A}).json()
    assert len(body["records"]["cart"]) == 1 and CartItem.objects.filter(cart__user=me).count() == 1


def test_payment_preview_shows_only_the_shoppers_own_address_and_cards(world, seller, shop):
    product = make_product(world, seller, shop, price="50")
    me, stranger = make_user("a@example.com", stripe_customer_id="cus_me"), make_user("b@example.com")
    FakeGateway.customers = {"cus_me": [{"id": "pm_1", "last4": "4242"}]}
    client = fill(me, product, 1)
    mine, theirs = address(me), address(stranger, city="Secret Street")
    AddressAvailability.objects.create(
        address=mine, language_id=1, day="Monday", status="true", created_at=timezone.now()
    )
    assert call(client, "post", "payment_preview", {}).json()["message"] == "The address id field is required."
    body = call(client, "post", "payment_preview", {"address_id": mine.pk}).json()
    assert body["status"] is True and body["address"]["id"] == mine.pk
    assert body["address"]["availability"][0]["day"] == "Monday"
    assert body["records"]["order_details"]["total"] == "50.00"
    assert [c["id"] for c in body["payment_method"]] == ["pm_1"]
    leaked = call(client, "post", "payment_preview", {"address_id": theirs.pk}).json()
    assert leaked["status"] is True and leaked["address"] is None  # Laravel returned the stranger's address
    assert "Secret" not in str(leaked)


def test_payment_preview_for_self_pickup_needs_no_address(world, seller, shop):
    product = make_product(world, seller, shop, price="50")
    me, other = make_user("a@example.com"), make_user("b@example.com")
    client = fill(me, product, 1)
    SelfPickup.objects.create(user=other, receiver="Not Mine", created_at=timezone.now())
    mine = SelfPickup.objects.create(user=me, receiver="Me", created_at=timezone.now())
    body = call(client, "post", "payment_preview", {"delivery_option": "self_pickup"}).json()
    assert body["status"] is True and body["delivery_option"]["id"] == mine.pk
    stolen = call(client, "post", "payment_preview", {"delivery_option": "self_pickup", "address_id": 99999}).json()
    assert stolen["delivery_option"]["receiver"] == "Me"


def test_promo_code_is_checked_not_used_up_and_never_takes_more_than_the_cart(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    me = make_user()
    client = fill(me, product, 1)
    _, rows = coupon(recurrence="3")
    ask = {"code": "save10", "subtotal": "100"}  # the code is not case sensitive
    for _ in range(5):  # pressing "apply" again and again does not use it up
        body = call(client, "post", "apply_promo_code", ask).json()
        assert body["status"] is True and body["payment_calculation"]["promo_code_discount"] == 10.0
        assert body["data"]["total"] == 90.0
    for row in rows:
        row.refresh_from_db()
        assert row.recurrence == "3"
    big, _ = coupon("BIG", value=500, kind="fix")
    assert call(client, "post", "apply_promo_code", {"code": "BIG", "subtotal": 1}).json()["data"]["total"] == 0.0
    assert big.pk


def test_promo_code_refusals(world, seller, shop):
    product = make_product(world, seller, shop, price="100")
    client = fill(make_user(), product, 1)
    coupon("OLD", days=(-5, -1))
    coupon("USED", recurrence="0")
    coupon("PANAMA", country=2)
    gone, _ = coupon("GONE")
    gone.is_deleted = True
    gone.save()
    said = lambda code: call(client, "post", "apply_promo_code", {"code": code, "subtotal": 1}).json()["message"]  # noqa: E731
    assert said("OLD") == "Promo code has been expired."
    assert said("USED") == "You can not use this promo code."
    assert said("PANAMA") == "Your promo code is invalid."
    assert said("GONE") == "Your promo code is invalid."
    assert said("nope") == "Your promo code is invalid."
    assert call(client, "post", "apply_promo_code", {"subtotal": 1}).json()["message"] == "The code field is required."
    assert (
        call(client, "post", "apply_promo_code", {"code": "A"}).json()["message"] == "The subtotal field is required."
    )
    assert call(client, "post", "apply_promo_code", {"code": ["A"], "subtotal": 1}).json()["status"] is False
    assert call(APIClient(), "post", "apply_promo_code", {"code": "A", "subtotal": 1}).status_code == 401


def test_a_coupon_without_dates_counts_as_expired(world, seller, shop):
    client = fill(make_user(), make_product(world, seller, shop), 1)
    c, _ = coupon("NODATE")
    Coupon.objects.filter(pk=c.pk).update(start_date=None)
    assert call(client, "post", "apply_promo_code", {"code": "NODATE", "subtotal": 1}).json()["message"] == (
        "Promo code has been expired."
    )
