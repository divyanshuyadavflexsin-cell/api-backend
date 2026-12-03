import json
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.authn.tokens import issue_token
from apps.catalog.models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Product,
    ProductDescription,
)
from apps.common.php_serialize import read_attribute_choices
from apps.notifications.models import Notification
from apps.orders.models import Order, OrderItem, SelfPickup
from apps.payments.models import Payment
from apps.vendors.models import Store, StoreAddress

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


def person(user_type, email, actions=ALL, country=1):
    permission = [
        {
            "name": "Order Management",
            "is_checked": True,
            "permission": [{"name": a, "is_checked": a in actions} for a in ALL],
        }
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name="P", last_name="Q", country_id=country, role=role.pk
    )


def api(who, country=1):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", HTTP_COUNTRY_ID=str(country))
    return client


def product(world, name, owner, country="india"):
    store = Store.objects.create(created_by=owner.pk)
    StoreAddress.objects.create(store=store, language=world["en"], store_name=f"{name} store")
    p = Product.objects.create(
        store=store, country=world[country], created_by=owner.pk, product_sku=f"SKU-{name}", price=Decimal("10")
    )
    ProductDescription.objects.create(
        product=p,
        language=world["en"],
        product_name=name,
        featured_image_name="a.png",
        featured_dir_name="store_documents",
    )
    return p


def order(world, buyer, items, code="ORD1", pickup=False, pickup_otp=None, country="india"):
    payment = Payment.objects.create(user=buyer, payment_type="card", status="succeeded", amount=Decimal("30"))
    o = Order.objects.create(
        user=buyer,
        payment=payment,
        country=world[country],
        custom_order_id=code,
        amount=Decimal("30"),
        total_amount=Decimal("33"),
        estimated_tax=Decimal("3"),
        is_self_pickup=1 if pickup else 0,
        pickup_otp=pickup_otp,
        status="ordered",
        created_at=timezone.now(),
    )
    made = []
    for n, (p, qty, price) in enumerate(items, 1):
        made.append(
            OrderItem.objects.create(
                order=o,
                product=p,
                price=Decimal(price),
                quantity=qty,
                status="ordered",
                custom_order_item_id=f"{code}-{n}",
                currency="usd",
                created_at=timezone.now(),
            )
        )
    return o, made


def test_php_serialized_attribute_choices_are_read():
    raw = 'a:2:{i:0;a:2:{s:7:"attr_id";i:46;s:18:"attribute_value_id";i:10;}i:1;a:2:{s:7:"attr_id";i:47;s:18:"attribute_value_id";i:13;}}'
    assert read_attribute_choices(raw) == [(46, 10), (47, 13)]
    assert read_attribute_choices('[{"attr_id": 1, "attribute_value_id": 2}]') == [(1, 2)]
    assert read_attribute_choices("") == [] and read_attribute_choices("garbage") == []


def test_each_user_sees_only_the_order_items_of_their_own_products_and_their_country(world):
    admin, buyer = person("admin", "admin@example.com"), person("user", "buyer@example.com")
    vera, wes = person("vendor", "vera@example.com"), person("vendor", "wes@example.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    pana = product(world, "Pana", wes, country="panama")
    order(world, buyer, [(mine, 2, "10"), (theirs, 1, "5")], code="A1")
    order(world, buyer, [(pana, 1, "7")], code="P1", country="panama")

    everything = api(admin).get(URL + "admin/orders/list").json()
    assert everything["paginate"][0]["total_records"] == 2  # the Panama item belongs to the other country
    assert {r["product"]["name"] for r in everything["records"]} == {"Mine", "Theirs"}
    row = next(r for r in everything["records"] if r["product"]["name"] == "Mine")
    assert (row["line_total"], row["quantity"], row["customer_name"], row["payment_type"]) == (
        "10.00",
        2,
        "P Q",
        "card",
    )
    assert row["store_name"] == "Mine store" and row["product"]["image_url"].endswith("/storage/store_documents/a.png")
    assert [r["product"]["name"] for r in api(vera).get(URL + "admin/orders/list").json()["records"]] == ["Mine"]
    assert api(person("user", "c@example.com")).get(URL + "admin/orders/list").status_code == 403
    assert APIClient().get(URL + "admin/orders/list").status_code == 401
    assert api(person("sub_admin", "view@example.com", ["EDIT"])).get(URL + "admin/orders/list").status_code == 403


def test_the_list_filters_by_status_group_store_keyword_and_age(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p1, p2 = product(world, "Alpha", vera), product(world, "Beta", vera)
    _, (a,) = order(world, buyer, [(p1, 1, "1")], code="X1")
    _, (b,) = order(world, buyer, [(p2, 1, "1")], code="Y2")
    OrderItem.objects.filter(pk=b.pk).update(
        status="delivered", created_at=timezone.now() - timezone.timedelta(days=40)
    )
    names = lambda q: [r["product"]["name"] for r in api(admin).get(URL + "admin/orders/list?" + q).json()["records"]]  # noqa: E731
    assert names("status=open") == ["Alpha"] and names("status=close") == ["Beta"] and names("status=cancel") == []
    assert names("status=delivered") == ["Beta"]
    assert (
        names("keyword=y2") == ["Beta"]
        and names("keyword=alpha") == ["Alpha"]
        and names("keyword=Beta store") == ["Beta"]
    )
    assert names(f"store_id={p1.store_id}") == ["Alpha"]
    assert names("days=7") == ["Alpha"] and sorted(names("days=90")) == ["Alpha", "Beta"]
    assert a.pk and names("per_page=1&page=2") == ["Alpha"]


def test_order_details_use_the_line_price_and_quantity_ordered_and_the_attributes_bought_with(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p = product(world, "Shirt", vera)
    Product.objects.filter(pk=p.pk).update(
        quantity=999, price=Decimal("50")
    )  # stock and today's price are not the order's
    attr = Attribute.objects.create(type="dropdown", country=world["india"])
    AttributeDescription.objects.create(attribute=attr, language=world["en"], attribute_name="Size")
    value = AttributeValue.objects.create(attribute=attr, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=attr, attribute_value=value, language=world["en"], attribute_value_name="Large"
    )
    o, (item,) = order(world, buyer, [(p, 2, "12.50")], code="D1")
    OrderItem.objects.filter(pk=item.pk).update(
        order_storage=f'a:1:{{i:0;a:2:{{s:7:"attr_id";i:{attr.pk};s:18:"attribute_value_id";i:{value.pk};}}}}'
    )
    from apps.locations.models import Address

    o.address = Address.objects.create(
        user=buyer, language=world["en"], full_name="Bea Buyer", address_1="Flat 1", city="Delhi", zip_code="1"
    )
    o.save()
    body = api(admin).get(URL + "admin/order-detail/D1").json()
    assert body["order"]["total_amount"] == "33.00" and body["order"]["payment_type"] == "card"
    (line,) = body["items"]
    assert (line["quantity"], line["price"], line["line_total"]) == (2, "6.25", "12.50")
    assert line["attributes"] == [{"attribute_name": "Size", "attribute_value": "Large"}]
    assert body["customer"]["address"]["full_name"] == "Bea Buyer" and body["customer"]["self_pickup"] is None
    assert api(person("vendor", "other@example.com")).get(URL + "admin/order-detail/D1").json()["status"] is False
    assert api(vera).get(URL + "admin/order-detail/D1").json()["status"] is True
    assert api(admin).get(URL + "admin/order-detail/NOPE").status_code == 404


def test_a_pickup_order_shows_the_receiver_that_belongs_to_it(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p = product(world, "Cake", vera)
    early = SelfPickup.objects.create(
        user=buyer, receiver="First ever", created_at=timezone.now() - timezone.timedelta(days=9)
    )
    later = SelfPickup.objects.create(
        user=buyer, receiver="For this order", created_at=timezone.now() - timezone.timedelta(days=1)
    )
    order(world, buyer, [(p, 1, "5")], code="S1", pickup=True, pickup_otp="123456")
    SelfPickup.objects.create(
        user=buyer, receiver="After the order", created_at=timezone.now() + timezone.timedelta(days=2)
    )
    assert early.pk and later.pk
    body = api(admin).get(URL + "admin/order-detail/S1").json()
    assert body["customer"]["self_pickup"]["receiver"] == "For this order"  # Laravel showed "First ever"
    assert body["customer"]["address"] is None and body["order"]["is_self_pickup"] is True


def status(client, item, value):
    return client.post(URL + "order/change_status", {"order_item_id": item.pk, "status": value}, format="json").json()


def test_status_only_moves_forward_stamps_the_date_and_notifies_the_customer(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p = product(world, "Lamp", vera)
    _, (item,) = order(world, buyer, [(p, 1, "5")], code="T1")
    client = api(admin)
    assert status(client, item, "packed")["status"] is True
    item.refresh_from_db()
    assert item.status == "packed" and item.packedDate is not None
    sent = Notification.objects.filter(user=buyer, type="order_status")
    assert sorted(n.language.language_code for n in sent) == ["en", "es"]
    assert {n.language.language_code: n.data for n in sent}["es"] == "Su artículo del pedido #T1-1 ha sido empacado."
    assert status(client, item, "ordered")["message"] == "An order cannot go back to an earlier status."
    assert status(client, item, "packed")["message"] == "The order is already in this status."
    assert status(client, item, "teleported")["message"] == "The status is not valid."
    assert status(client, item, "shipped")["status"] is True
    assert Notification.objects.filter(user=vera, type="vendor_order_status").count() == 2  # shipped tells the vendor
    assert status(client, item, "delivered")["status"] is True
    assert status(client, item, "cancelled")["message"] == "A delivered order cannot be changed."


def test_an_item_can_be_cancelled_until_it_is_delivered_and_only_by_someone_who_sees_it(world):
    buyer = person("user", "b@example.com")
    vera, wes = person("vendor", "v@e.com"), person("vendor", "w@e.com")
    viewer = person("sub_admin", "view@example.com", ["VIEW"])
    p = product(world, "Lamp", vera)
    _, (item,) = order(world, buyer, [(p, 1, "5")], code="C1")
    assert (
        api(viewer)
        .post(URL + "order/change_status", {"order_item_id": item.pk, "status": "packed"}, format="json")
        .status_code
        == 403
    )
    assert status(api(wes), item, "packed")["message"] == "Order not found"  # not wes's product
    assert status(api(person("user", "cust@example.com")), item, "cancelled") == {
        "message": "You do not have permission to do this.",
        "status": False,
        "code": 403,
    }
    assert status(api(vera), item, "cancelled")["status"] is True
    item.refresh_from_db()
    assert item.status == "cancelled" and item.cancelDate is not None


def test_a_pickup_order_is_delivered_only_with_its_code_and_wrong_codes_are_limited(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p = product(world, "Cake", vera)
    _, items = order(world, buyer, [(p, 1, "5"), (p, 1, "5")], code="K1", pickup=True, pickup_otp="654321")
    other, _ = order(world, buyer, [(p, 1, "5")], code="K2", pickup=True, pickup_otp="111111")
    client = api(admin)
    assert status(client, items[0], "shipped")["message"] == "This status is not used for this kind of order."
    assert (
        status(client, items[0], "delivered")["message"]
        == "A pickup order is delivered with the customer's pickup code."
    )

    def verify(code, order_id="K1"):
        return client.post(URL + "self-pickup/verify-otp", {"otp": code, "order_id": order_id}, format="json").json()

    assert verify("111111")["status"] is False  # K2's code does not open K1 (Laravel matched it across all orders)
    assert verify("12")["message"] == "The otp must be 6 digits."
    assert client.post(URL + "self-pickup/verify-otp", {"otp": "654321"}, format="json").json()["message"] == (
        "The order id field is required."
    )
    done = verify("654321")
    assert done["status"] is True and done["data"] == {
        "order_id": items[0].order_id,
        "custom_order_id": "K1",
        "items_updated": 2,
    }
    assert {i.status for i in OrderItem.objects.filter(order=items[0].order)} == {"delivered"}
    assert verify("654321")["message"] == "Invalid or already used OTP."  # one use
    assert Order.objects.get(pk=other.pk).pickup_otp_verified_at is None
    for _ in range(10):
        verify("000000", "K2")
    assert verify("111111", "K2")["message"] == "Too many wrong codes. Please try again later."


def report_person(user_type, email, actions=("VIEW",)):
    permission = [
        {"name": "Report", "is_checked": True, "permission": [{"name": a, "is_checked": a in actions} for a in ALL]}
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type=user_type, status=1, first_name="R", last_name="S", country_id=1, role=role.pk
    )


def test_the_reports_add_up_the_whole_range_and_do_not_count_cancelled_items_as_sales(world):
    admin, buyer = person("admin", "admin@example.com"), person("user", "b@example.com")
    vera, wes = report_person("vendor", "v@e.com"), report_person("vendor", "w@e.com")
    mine, theirs = product(world, "Mine", vera), product(world, "Theirs", wes)
    today = timezone.now()
    o1, (a1, b1) = order(world, buyer, [(mine, 2, "10"), (theirs, 1, "5")], code="R1")
    o2, (a2,) = order(world, buyer, [(mine, 3, "10")], code="R2")
    OrderItem.objects.filter(pk=a2.pk).update(status="cancelled")  # a cancelled item is not a sale
    old, _ = order(world, buyer, [(mine, 9, "10")], code="OLD")
    Order.objects.filter(pk=old.pk).update(created_at=today - timezone.timedelta(days=90))
    assert o1.pk and o2.pk and b1.pk

    body = api(admin).get(URL + "admin/orders-report").json()
    assert body["paginate"][0]["total_records"] == 2  # the old order is outside this month's range
    assert body["summary"] == {"orders": 2, "items": 2 + 0, "units": 3, "amount": "15.00", "cancelled_items": 1}
    rows = {r["custom_order_id"]: r for r in body["records"]}
    assert (rows["R1"]["items"], rows["R1"]["amount"], rows["R1"]["cancelled_items"]) == (2, "15.00", 0)
    assert (rows["R2"]["amount"], rows["R2"]["cancelled_items"]) == ("0.00", 1)
    assert rows["R1"]["customer_name"] == "P Q" and rows["R1"]["payment_type"] == "card"
    # the page size does not change the totals
    paged = api(admin).get(URL + "admin/orders-report?per_page=1").json()
    assert len(paged["records"]) == 1 and paged["summary"]["amount"] == "15.00"
    # a wider range reaches the old order
    wide = api(admin).get(URL + f"admin/orders-report?from_date={(today - timezone.timedelta(days=120)).date()}").json()
    assert wide["summary"]["amount"] == "25.00"
    # a vendor's report holds only their own products
    mine_only = api(vera).get(URL + "admin/orders-report").json()
    assert mine_only["summary"]["amount"] == "10.00"
    assert api(wes).get(URL + "admin/orders-report").json()["summary"]["amount"] == "5.00"


def test_the_sales_report_gives_totals_days_and_best_sellers(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    big, small = product(world, "Big", vera), product(world, "Small", vera)
    order(world, buyer, [(big, 1, "100"), (small, 4, "5")], code="S1")
    body = api(admin).get(URL + "admin/sales-report").json()
    assert body["summary"]["amount"] == "105.00" and body["summary"]["units"] == 5
    assert [(d["orders"], d["amount"]) for d in body["daily"]] == [(1, "105.00")]
    assert [(p["name"], p["amount"]) for p in body["top_products"]] == [("Big", "100.00"), ("Small", "5.00")]


def test_report_dates_are_checked_and_only_roles_with_the_report_permission_may_read(world):
    admin = person("admin", "admin@example.com")
    client = api(admin)
    assert client.get(URL + "admin/orders-report?from_date=nope").json()["status"] is False
    bad = client.get(URL + "admin/orders-report?from_date=2026-05-02&to_date=2026-05-01").json()
    assert bad["message"] == "The to date must be a date after or equal to the from date."
    assert (
        "at most 366 days"
        in client.get(URL + "admin/sales-report?from_date=2020-01-01&to_date=2026-01-01").json()["message"]
    )
    assert api(report_person("sub_admin", "r@e.com")).get(URL + "admin/orders-report").status_code == 200
    assert api(person("sub_admin", "orders-only@e.com")).get(URL + "admin/orders-report").status_code == 403
    assert api(person("user", "c@e.com")).get(URL + "admin/sales-report").status_code == 403
    assert APIClient().get(URL + "admin/orders-report").status_code == 401


def test_the_csv_export_has_every_row_and_writes_formula_looking_text_as_text(world):
    admin, vera = person("admin", "admin@example.com"), person("vendor", "v@e.com")
    buyer = User.objects.create(
        email="b@e.com", user_type="user", status=1, first_name="=cmd()", last_name="x", country_id=1
    )
    p = product(world, "Mine", vera)
    order(world, buyer, [(p, 1, "10")], code="C1")
    order(world, buyer, [(p, 1, "10")], code="C2")
    response = api(admin).get(URL + "admin/orders-report/export?per_page=1")
    assert response["Content-Type"].startswith("text/csv")
    assert response["Content-Disposition"].startswith('attachment; filename="orders-report-')
    lines = response.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Order Id,Ordered at,Customer") and len(lines) == 3  # every row, not one page
    assert "'=cmd() x" in lines[1]
    assert api(vera).get(URL + "admin/orders-report/export").status_code == 403


def test_a_pickup_expiry_time_can_be_set_for_a_pickup_item_only(world):
    admin, buyer, vera = (
        person("admin", "admin@example.com"),
        person("user", "b@example.com"),
        person("vendor", "v@e.com"),
    )
    p = product(world, "Cake", vera)
    _, (pickup_item,) = order(world, buyer, [(p, 1, "5")], code="X1", pickup=True, pickup_otp="123456")
    _, (delivery_item,) = order(world, buyer, [(p, 1, "5")], code="X2")
    client = api(admin)

    def expiry(item, value):
        body = {"order_item_id": item.pk, "pickup_expiry_date": value}
        return client.post(URL + "order/change_status", body, format="json").json()

    when = int((timezone.now() + timezone.timedelta(days=3)).timestamp())
    assert expiry(pickup_item, when) == {
        "status": True,
        "message": "Pickup Expiry date added successfully",
        "code": 200,
    }
    pickup_item.refresh_from_db()
    assert pickup_item.pickupExpiryDate is not None and pickup_item.status in (
        None,
        "ordered",
    )  # the status is untouched
    bad = "The pickup expiry date is not valid."
    past = int((timezone.now() - timezone.timedelta(days=1)).timestamp())
    assert [expiry(pickup_item, v)["message"] for v in (past, "soon", "1e9", -5, when * 1000, "9" * 20)] == [bad] * 6
    assert expiry(delivery_item, when)["message"] == "This status is not used for this kind of order."
    assert (
        client.post(
            URL + "order/change_status", {"order_item_id": 999999, "pickup_expiry_date": when}, format="json"
        ).json()["message"]
        == "Order not found"
    )
