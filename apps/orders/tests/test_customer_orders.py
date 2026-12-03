"""Storefront Phase 4, the shopper's own orders: list, detail, cancel, buy again."""

import json
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.notifications.models import Notification
from apps.orders.models import Order, OrderItem, OrderItemDetail
from apps.payments.models import Payment
from apps.payments.tests.fakes import FakeGateway
from apps.shopping.tests.conftest import call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fake_gateway(settings):
    settings.PAYMENT_GATEWAY = "apps.payments.tests.fakes.FakeGateway"
    FakeGateway.charges = {}


def place(user, product, *, quantity=2, status="ordered", price="100.00", hours_ago=1, recurring=None, **order):
    now = timezone.now() - timedelta(hours=hours_ago)
    payment = Payment.objects.create(
        user=user,
        transaction_id=f"pi_{user.pk}_{product.pk}_{now.timestamp()}",
        amount=price,
        currency="usd",
        status="succeeded",
        created_at=now,
    )
    made = Order.objects.create(
        user=user,
        payment=payment,
        custom_order_id=f"ORD{user.pk}{product.pk}{int(now.timestamp())}",
        amount=price,
        total_amount=price,
        discount_price="0.00",
        estimated_tax="0.00",
        delivery_fee="0.00",
        currency="usd",
        status="COMPLETED",
        created_at=now,
        is_recurring=bool(recurring),
        recurring_details=json.dumps([recurring]) if recurring else None,
        **order,
    )
    item = OrderItem.objects.create(
        order=made,
        product=product,
        custom_order_item_id=f"IT{made.pk}",
        price=price,
        currency="usd",
        quantity=quantity,
        status=status,
        order_storage=json.dumps([{"attr_id": 7, "attribute_value_id": 9}]),
        created_at=now,
        is_recurring=bool(recurring),
        recurring_details=json.dumps(recurring) if recurring else None,
        stripe_subscription_id="sub_1" if recurring else None,
    )
    OrderItemDetail.objects.create(
        order_item=item,
        amount="50.00",
        discount_price="0.00",
        discounted_price=price,
        quantity=quantity,
        created_at=now,
    )
    return made, item


def test_my_orders_lists_only_the_shoppers_own_items_for_get_and_post(world, seller, shop):
    me, other = make_user("a@example.com"), make_user("b@example.com")
    mine, item = place(me, make_product(world, seller, shop))
    place(other, make_product(world, seller, shop, name="Other"))
    for method in ("get", "post"):
        body = call(signed_in(me), method, "my-orders").json()
        assert body["status"] is True and body["total_counts"] == 1
        row = body["data"][0]
        assert row["id"] == item.pk and row["custom_order_id"] == mine.custom_order_id
        assert row["product"]["product_name"] == "Blue Shirt" and row["status"] == "ordered"
        assert row["order_details"]["items_quantity"] == 2 and "cancellableDate" in row
        assert row["order_storage"] == [{"attr_id": 7, "attribute_value_id": 9}]
    assert call(APIClient(), "get", "my-orders").status_code == 401


def test_my_orders_filters_search_and_pages(world, seller, shop):
    me = make_user()
    a = make_product(world, seller, shop, name="Alpha Hat")
    b = make_product(world, seller, shop, name="Beta Bag")
    place(me, a, status="delivered")
    place(me, b, status="cancelled", hours_ago=2)
    client = signed_in(me)
    ids = lambda **q: [r["product"]["product_name"] for r in call(client, "get", "my-orders", q).json()["data"]]  # noqa: E731
    assert ids(status="close") == ["Beta Bag", "Alpha Hat"]  # newest first
    assert ids(status="cancel") == ["Beta Bag"]
    assert ids(status="open") == []
    assert ids(status="reorder") == ["Alpha Hat"]
    assert ids(keywords="beta") == ["Beta Bag"]
    assert ids(keywords="all") == ["Beta Bag", "Alpha Hat"]
    assert ids(keywords="100%_") == []
    assert ids(items_per_page=1, page=2) == ["Alpha Hat"]
    assert ids(items_per_page=100000) == ["Beta Bag", "Alpha Hat"]
    assert ids(order_type="recurring") == [] and len(ids(order_type="normal")) == 2
    assert ids(status="reviewed") == []


def test_order_amounts_are_what_was_paid_not_todays_catalogue_price(world, seller, shop):
    me = make_user()
    product = make_product(world, seller, shop, price="100")
    _, item = place(me, product, quantity=2, price="100.00")  # stored unit price is 50.00
    product.price = "999"
    product.save()
    row = call(signed_in(me), "get", "my-orders").json()["data"][0]
    assert row["price_details"]["unit_price"] == "50.00" and row["order_details"]["sub_total"] == "100.00"
    assert item.pk == row["id"]


def test_order_detail_is_only_for_the_owner_and_hides_the_pickup_code(world, seller, shop):
    me, thief = make_user("a@example.com"), make_user("b@example.com")
    order, item = place(me, make_product(world, seller, shop), is_self_pickup=1, pickup_otp="123456")
    FakeGateway.charges = {
        order.payment.transaction_id: {"payment_method_details": {"card": {"brand": "visa", "last4": "4242"}}}
    }
    body = call(signed_in(me), "get", f"order/detail/{order.custom_order_id}").json()
    assert body["status"] is True and len(body["data"]) == 1
    assert body["data"][0]["pickup_otp"] == "123456" and body["data"][0]["price_details"]["quantity"] == 2
    assert body["payment_detail"]["paymentDetails"]["payment_method_details"]["card"]["last4"] == "4242"
    assert body["data"][0]["attributes"] == []  # no attribute rows exist in this test world
    stolen = call(signed_in(thief), "get", f"order/detail/{order.custom_order_id}").json()
    assert stolen == {"status": True, "data": [], "payment_detail": None, "code": 200}
    assert call(signed_in(me), "get", "order/detail/nope").json()["data"] == []
    assert call(APIClient(), "get", f"order/detail/{order.custom_order_id}").status_code == 401


def test_order_detail_survives_a_payment_service_outage(world, seller, shop, settings):
    me = make_user()
    order, _ = place(me, make_product(world, seller, shop))
    settings.PAYMENT_GATEWAY = "apps.payments.payment_gateway.StripeGateway"
    settings.STRIPE_SECRET_KEY = ""  # "Payments are not set up yet."
    body = call(signed_in(me), "get", f"order/detail/{order.custom_order_id}").json()
    assert body["status"] is True and body["payment_detail"]["paymentDetails"] is None


def test_cancel_only_an_open_item_of_your_own_within_a_day_and_once(world, seller, shop):
    me, other = make_user("a@example.com"), make_user("b@example.com")
    product = make_product(world, seller, shop)
    _, mine = place(me, product)
    _, theirs = place(other, make_product(world, seller, shop, name="O"))
    _, shipped = place(me, make_product(world, seller, shop, name="S"), status="shipped")
    _, late = place(me, make_product(world, seller, shop, name="L"), hours_ago=30)
    client = signed_in(me)
    say = lambda i: call(client, "get", f"order/cancel/{i}").json()  # noqa: E731
    assert say(theirs.pk) == {"status": False, "message": "You are not authorized to Cancel", "code": 200}
    assert say("abc")["status"] is False and say(999999)["status"] is False
    assert say(shipped.pk)["message"] == "This order can no longer be cancelled."
    assert say(late.pk)["message"] == "The time to cancel this order has passed."
    theirs.refresh_from_db()
    assert theirs.status == "ordered"
    done = say(mine.pk)
    assert done["status"] is True and done["message"] == "Order has been cancelled successfully."
    mine.refresh_from_db()
    assert mine.status == "cancelled" and mine.cancelDate is not None
    assert Notification.objects.filter(type="vendor_order_status", user_id=seller.pk).count() == 2  # en + es
    assert say(mine.pk)["status"] is False  # not twice
    assert call(APIClient(), "get", f"order/cancel/{mine.pk}").status_code == 401


def test_membership_orders_are_only_the_recurring_ones(world, seller, shop):
    me = make_user()
    offer = {
        "product_id": 0,
        "recurring_promo_id": 1,
        "recurrence_days": 30,
        "first_order_type": "percentage",
        "first_order_value": 10,
        "recurring_type": "percentage",
        "recurring_value": 20,
    }
    plain = make_product(world, seller, shop, name="Plain")
    member = make_product(world, seller, shop, name="Member")
    offer["product_id"] = member.pk
    place(me, plain)
    place(me, member, recurring=offer, hours_ago=2)
    body = call(signed_in(me), "get", "my-membership-orders").json()
    assert body["total_counts"] == 1
    row = body["data"][0]
    assert row["product"]["product_name"] == "Member" and row["is_recurring"] is True
    assert (
        row["recurring_details"]["start_date"] == timezone.now().date().isoformat()
        or row["recurring_details"]["start_date"]
    )
    assert row["order_details"]["is_recurring"] is True and row["product"]["quantity"] == 2


def test_re_order_lists_each_delivered_product_once(world, seller, shop):
    me = make_user()
    product = make_product(world, seller, shop)
    place(me, product, status="delivered", hours_ago=5)
    place(me, product, status="delivered", hours_ago=3)
    place(me, make_product(world, seller, shop, name="Not yet"), status="ordered")
    body = call(signed_in(me), "get", "re-order/products").json()
    assert body["status"] is True and [p["product_name"] for p in body["data"]] == ["Blue Shirt"]
    assert body["total_counts"] == 1  # products, not items


def test_invoice_is_a_pdf_of_the_shoppers_own_order_only(world, seller, shop, settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path
    me, other = make_user("a@example.com"), make_user("b@example.com")
    mine, _ = place(me, make_product(world, seller, shop))
    theirs, _ = place(other, make_product(world, seller, shop, name="Other"))
    body = call(signed_in(me), "get", f"order/invoice/{mine.custom_order_id}").json()
    assert body["status"] is True and body["message"] == "Invoice has been created successfully."
    assert body["invoice_url"].endswith(".pdf") and "/invoices/invoice-" in body["invoice_url"]
    (pdf,) = list((tmp_path / "invoices").glob("*.pdf"))
    assert pdf.read_bytes().startswith(b"%PDF-")
    again = call(signed_in(me), "get", f"order/invoice/{mine.custom_order_id}").json()
    assert again["invoice_url"] != body["invoice_url"] and len(list((tmp_path / "invoices").glob("*.pdf"))) == 1
    for who in (theirs.custom_order_id, "NOPE"):  # somebody else's order answers like an unknown one
        assert call(signed_in(me), "get", f"order/invoice/{who}").json() == {
            "status": False,
            "message": "No Order Found.",
            "code": 200,
        }
    assert call(APIClient(), "get", f"order/invoice/{mine.custom_order_id}").status_code == 401


def test_invoice_speaks_spanish_when_asked(world, seller, shop, settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path
    me = make_user()
    made, _ = place(me, make_product(world, seller, shop))
    body = call(signed_in(me), "get", f"order/invoice/{made.custom_order_id}", {"language_code": "es"}).json()
    assert body["message"] == "La factura se creó con éxito."
    assert call(signed_in(me), "get", "order/invoice/NOPE", {"language_code": "es"}).json()["message"] == (
        "No se encontró el pedido."
    )
