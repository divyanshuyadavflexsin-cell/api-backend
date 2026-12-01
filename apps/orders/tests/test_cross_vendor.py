"""One vendor (or staff member) must never reach another vendor's product or order, whatever permissions their role
ticks. The permission says WHAT a person may do; these tests check WHOSE data they may do it to."""

import json
from decimal import Decimal

import pytest

from apps.accounts.models import Role, User
from apps.catalog.models import Product
from apps.orders.models import Order, OrderItem
from apps.orders.tests.test_orders import api, order, product

pytestmark = pytest.mark.django_db
URL = "/api/v1/"
ALL = ["VIEW", "ADD", "EDIT", "DELETE"]


def vendor(email, **extra_modules):
    modules = {"Product": ALL, "Order Management": ALL, "Store": ALL, **extra_modules}
    permission = [
        {"name": name, "is_checked": True, "permission": [{"name": a, "is_checked": True} for a in actions]}
        for name, actions in modules.items()
    ]
    role = Role.objects.create(name=f"r-{email}", guard_name="1", country_id=1, permission=json.dumps(permission))
    return User.objects.create(
        email=email, user_type="supplier", status=1, first_name="P", last_name="Q", country_id=1, role=role.pk
    )


def refused(response) -> bool:
    """Not found, forbidden, or an error body: anything but a success."""
    body = response.json() if response.content else {}
    return response.status_code >= 400 or body.get("status") is False


def test_a_vendor_cannot_read_change_or_delete_another_vendors_product(world):
    owner, intruder = vendor("owner@e.com"), vendor("intruder@e.com")
    theirs = product(world, "Theirs", owner)
    client = api(intruder)

    assert refused(client.get(URL + f"product/edit?product_id={theirs.pk}"))
    assert refused(client.post(URL + f"product/update/{theirs.pk}", {"price": "1"}, format="json"))
    assert refused(client.delete(URL + f"product/delete/{theirs.pk}"))
    inventory = {"product_id": theirs.pk, "inventories": [{"quantity": 999}]}
    assert refused(client.post(URL + "product/inventory/manage", inventory, format="json"))
    assert refused(client.get(URL + f"product/inventory/list?product_id={theirs.pk}"))

    theirs.refresh_from_db()
    assert theirs.is_deleted is False and theirs.price == Decimal("10")  # nothing changed

    # the owner is not locked out of their own product by any of this
    assert not refused(api(owner).get(URL + f"product/edit?product_id={theirs.pk}"))


def test_a_vendor_cannot_read_or_change_another_vendors_order(world):
    owner, intruder = vendor("owner@e.com"), vendor("intruder@e.com")
    buyer = User.objects.create(email="buyer@e.com", user_type="user", status=1, country_id=1)
    theirs = product(world, "Theirs", owner)
    made, (item,) = order(world, buyer, [(theirs, 1, "10")], code="SECRET1", pickup=True, pickup_otp="123456")
    client = api(intruder)

    assert refused(client.get(URL + "admin/order-detail/SECRET1"))
    change = {"order_item_id": item.pk, "status": "cancelled"}
    assert refused(client.post(URL + "order/change_status", change, format="json"))
    assert refused(client.post(URL + "self-pickup/verify-otp", {"order_id": "SECRET1", "otp": "123456"}, format="json"))
    listing = client.get(URL + "admin/orders/list").json()
    assert "SECRET1" not in json.dumps(listing)

    item.refresh_from_db()
    assert item.status == "ordered"  # untouched
    assert Order.objects.filter(pk=made.pk, is_deleted=False).exists()
    assert not refused(api(owner).get(URL + "admin/order-detail/SECRET1"))


def test_a_staff_member_of_no_store_sees_no_products_or_orders(world):
    owner = vendor("owner@e.com")
    staff = vendor("staff@e.com")
    User.objects.filter(pk=staff.pk).update(user_type="staff")
    buyer = User.objects.create(email="buyer@e.com", user_type="user", status=1, country_id=1)
    theirs = product(world, "Theirs", owner)
    order(world, buyer, [(theirs, 1, "10")], code="SECRET2")

    client = api(staff)
    assert refused(client.get(URL + f"product/edit?product_id={theirs.pk}"))
    assert refused(client.get(URL + "admin/order-detail/SECRET2"))
    assert OrderItem.objects.count() == 1 and Product.objects.filter(pk=theirs.pk, is_deleted=False).exists()
