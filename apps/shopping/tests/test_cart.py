"""Storefront Phase 3, the cart: who owns what, shapes, money, and the holes of the Laravel code that are closed."""

from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.catalog.models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    ProductVariant,
    ProductVariantDescription,
)
from apps.orders.models import Order, OrderItem
from apps.payments.models import Discount, Payment
from apps.promotions.models import RecurringPromo
from apps.shopping.models import Cart, CartItem, TempCartItem
from apps.vendors.models import Store

from .conftest import GUEST_A, GUEST_B, call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def add(product, client=GUEST, **extra):
    body = {"product_id": product.pk, "quantity": 1, "price": "1"} | extra
    if client is GUEST:
        body.setdefault("unique_id", GUEST_A)
    return call(client, "post", "save-cart", body)


def read(client=GUEST, **extra):
    body = extra if client is not GUEST else {"unique_id": GUEST_A, **extra}
    return call(client, "post", "get-cart", body).json()


# ---------------------------------------------------------------- adding
def test_guest_adds_a_product_and_the_price_comes_from_the_catalogue(world, seller, shop):
    p = make_product(world, seller, shop, price="100")
    response = add(p, quantity=2, price="0.01")  # the browser's price is not believed
    assert response.status_code == 200
    body = response.json()
    assert body["status"] is True and body["is_update"] is False and body["code"] == 200
    assert body["records"]["quantity"] == 2 and body["records"]["price"] == "100.00"
    assert set(body["records"]) == {"cart_id", "quantity", "price", "has_any_recurrence", "product_attributes"}
    line = TempCartItem.objects.get()
    assert line.price == "100.00" and Cart.objects.get().unique_id == GUEST_A and Cart.objects.get().user_id is None
    assert CartItem.objects.count() == 0


def test_signed_in_shopper_adds_to_their_own_cart_whatever_the_body_says(world, seller, shop):
    p = make_product(world, seller, shop)
    me, other = make_user(), make_user("other@example.com")
    response = call(
        signed_in(me), "post", "save-cart", {"product_id": p.pk, "quantity": 1, "price": 1, "user_id": other.pk}
    )
    assert response.json()["status"] is True
    assert Cart.objects.get().user_id == me.pk and CartItem.objects.count() == 1 and TempCartItem.objects.count() == 0


def test_same_product_with_same_choices_is_one_line_and_different_choices_a_new_one(world, seller, shop):
    p = make_product(world, seller, shop)
    red, blue = [{"attr_id": 1, "attribute_value_id": 10}], [{"attr_id": 1, "attribute_value_id": 11}]
    add(p, selected_attribute=red)
    again = add(p, quantity=3, selected_attribute=red).json()
    assert again["records"]["quantity"] == 4 and Cart.objects.count() == 1
    add(p, selected_attribute=blue)
    assert Cart.objects.count() == 2
    add(p)  # no choices is yet another line
    assert Cart.objects.count() == 3
    add(p, selected_attribute='[{"attr_id":"1","attribute_value_id":"10"}]', quantity=1)  # JSON text, string ids
    assert Cart.objects.count() == 3 and TempCartItem.objects.filter(quantity=5).count() == 1


def test_a_variant_of_another_product_is_refused_and_a_real_one_sets_the_price(world, seller, shop):
    p, q = make_product(world, seller, shop, "One", price="100"), make_product(world, seller, shop, "Two")
    foreign = ProductVariant.objects.create(product=q, price="50", quantity=3)
    refused = add(p, product_variants=foreign.pk).json()
    assert refused["status"] is False and refused["message"] == "The selected product variants is invalid."
    mine = ProductVariant.objects.create(product=p, price="80", quantity=3)
    assert add(p, product_variants=mine.pk).json()["records"]["price"] == "80.00"
    assert add(p, product_variants="abc").json()["status"] is False


@pytest.mark.parametrize(
    ("drop", "message"),
    [
        ("product_id", "The product id field is required."),
        ("quantity", "The quantity field is required."),
        ("price", "The price field is required."),
    ],
)
def test_missing_fields_are_refused_with_laravel_messages(world, seller, shop, drop, message):
    p = make_product(world, seller, shop)
    body = {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": GUEST_A}
    body.pop(drop)
    response = call(GUEST, "post", "save-cart", body).json()
    assert response == {"status": False, "message": message, "code": 200}


def test_a_guest_without_a_usable_id_cannot_use_the_cart(world, seller, shop):
    p = make_product(world, seller, shop)
    for unique_id in (None, "", "abc", "x" * 200, "id with spaces and a ' quote 123456"):
        response = call(
            GUEST, "post", "save-cart", {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": unique_id}
        )
        assert response.json()["status"] is False
    assert Cart.objects.count() == 0
    assert (
        call(GUEST, "post", "get-cart", {}).json()["message"]
        == "The user id field is required when unique id is not present."
    )


def test_only_products_on_sale_can_be_added(world, seller, shop):
    draft = make_product(world, seller, shop, "Draft", status=False)
    gone = make_product(world, seller, shop, "Gone", is_deleted=True)
    closed = Store.objects.create(created_by=1, country=world["india"], status=False)
    hidden = make_product(world, seller, closed, "Hidden")
    for p in (draft, gone, hidden):
        assert add(p).json()["message"] == "The selected product id is invalid."
    assert add(type("P", (), {"pk": 999999})()).json()["status"] is False
    assert Cart.objects.count() == 0


@pytest.mark.parametrize("quantity", [0, -1, "abc", 10000, 1.5, "1e3", None])
def test_quantities_must_be_whole_numbers_in_range(world, seller, shop, quantity):
    p = make_product(world, seller, shop)
    response = call(
        GUEST, "post", "save-cart", {"product_id": p.pk, "quantity": quantity, "price": 1, "unique_id": GUEST_A}
    )
    assert response.status_code == 200 and response.json()["status"] is False
    assert Cart.objects.count() == 0


def test_a_cart_holds_at_most_one_hundred_lines(world, seller, shop):
    p = make_product(world, seller, shop)
    for _ in range(100):
        Cart.objects.create(unique_id=GUEST_A)
    assert add(p).json()["message"] == "Your cart is full."


def test_messages_come_in_spanish(world, seller, shop):
    p = make_product(world, seller, shop)
    response = call(
        GUEST,
        "post",
        "save-cart?language_code=es",
        {"product_id": p.pk, "quantity": 0, "price": 1, "unique_id": GUEST_A},
    )
    assert "cantidad" in response.json()["message"]


def test_an_expired_token_counts_as_a_guest_and_wrong_shaped_bodies_never_crash(world, seller, shop):
    p = make_product(world, seller, shop)
    stale = call(
        GUEST,
        "post",
        "save-cart",
        {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": GUEST_A},
        HTTP_AUTHORIZATION="Bearer nonsense",
    )
    assert stale.json()["status"] is True and TempCartItem.objects.count() == 1
    for url in (
        "save-cart",
        "get-cart",
        "update-cart-quantity",
        "update-cart-item",
        "get-total-cart-count",
        "move-to-save-for-later",
    ):
        for payload in ([], "text", 5, None):
            assert call(GUEST, "post", url, payload).status_code == 200


# ---------------------------------------------------------------- reading
def test_get_cart_has_the_laravel_shape_and_the_money_adds_up(world, seller, shop):
    kind = Discount.objects.create(discount_type="Per", language=world["en"])
    p = make_product(world, seller, shop, "Shirt", price="100", tax_on_product=10.0)
    from apps.catalog.models import ProductDescription

    ProductDescription.objects.filter(product=p).update(discount=20, discount_type=kind.pk)
    me = make_user()
    client = signed_in(me)
    add(p, client, quantity=2)
    body = read(client)
    assert body["status"] is True and set(body) == {"status", "records", "order_detials", "code"}
    assert set(body["records"]) == {"cart", "items_in_your_shopping_list", "customer_also_viewed"}
    row = body["records"]["cart"][0]
    item = row["cart_item"]
    assert row["user_id"] == me.pk and row["is_saved_for_later"] == 0 and row["has_any_recurrence"] is False
    assert item["product_name"] == "Shirt" and item["quantity"] == 2 and item["checkout"] is True
    assert item["price"] == "100.00" and item["original_price"] == "100.00" and item["discounted_price"] == "80.00"
    assert item["max_quantity"] == 50 and item["min_quantity"] == 5 and item["sold_by"] == "Sam"
    assert item["tax_percentage"] == 10.0 and item["tax_amount"] == "16.00" and item["attributes"] == []
    totals = body["order_detials"]
    assert totals["items_quantity"] == 2 and totals["sub_total"] == "200.00" and totals["discounts"] == "40.00"
    assert totals["discountType"] == "Per" and totals["delivery"] == "free"
    assert totals["tax_value"] == 16.0 and totals["estimated_total"] == 176.0 and totals["is_recurring"] is False
    assert totals["tax_breakdown"][0]["product_id"] == p.pk and totals["theians_used"] == "0.00"


def test_fixed_discounts_thousands_separators_and_unticked_lines(world, seller, shop):
    kind = Discount.objects.create(discount_type="Fix", language=world["en"])
    p = make_product(world, seller, shop, "Pricey", price="1500")
    q = make_product(world, seller, shop, "Cheap", price="10")
    from apps.catalog.models import ProductDescription

    ProductDescription.objects.filter(product=p).update(discount=100, discount_type=kind.pk)
    me = make_user()
    client = signed_in(me)
    add(p, client, quantity=2)
    add(q, client, quantity=3)
    assert read(client)["order_detials"]["sub_total"] == "3,030.00"
    assert read(client)["order_detials"]["discounts"] == "200.00"
    cheap = CartItem.objects.get(product=q)
    assert (
        call(client, "post", "update-cart-item", {"cart_item_id": cheap.pk, "checkout": False}).json()["status"] is True
    )
    body = read(client)
    assert body["order_detials"]["sub_total"] == "3,000.00" and body["order_detials"]["items_quantity"] == 2
    ticked = {r["cart_item"]["product_id"]: r["cart_item"]["checkout"] for r in body["records"]["cart"]}
    assert ticked == {p.pk: True, q.pk: False}
    call(client, "post", "update-cart-item", {"cart_item_id": cheap.pk, "checkout": "true"})
    assert read(client)["order_detials"]["sub_total"] == "3,030.00"


def test_a_guest_reads_only_their_own_cart_and_a_user_id_in_the_body_opens_nothing(world, seller, shop):
    p = make_product(world, seller, shop)
    add(p)
    other = make_user("other@example.com")
    add(p, signed_in(other))
    mine = read()
    assert len(mine["records"]["cart"]) == 1 and mine["records"]["cart"][0]["unique_id"] == GUEST_A
    theirs = call(GUEST, "post", "get-cart", {"unique_id": GUEST_B, "user_id": other.pk}).json()
    assert theirs["status"] is True and theirs["records"]["cart"] == []  # a guest id never shows a user's cart
    nobody = call(GUEST, "post", "get-cart", {"user_id": other.pk}).json()
    assert nobody["status"] is False


def test_guest_lines_always_count_for_checkout_and_attributes_are_spelled_out(world, seller, shop):
    p = make_product(world, seller, shop, "Tee", price="40")
    size = Attribute.objects.create(country=world["india"], product=p)
    AttributeDescription.objects.create(attribute=size, language=world["en"], attribute_name="Size")
    medium = AttributeValue.objects.create(attribute=size, product=p, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=size, attribute_value=medium, language=world["en"], attribute_value_name="M"
    )
    add(p, quantity=2, selected_attribute=[{"attr_id": size.pk, "attribute_value_id": medium.pk}])
    body = read()
    item = body["records"]["cart"][0]["cart_item"]
    assert item["checkout"] is True and body["order_detials"]["sub_total"] == "80.00"
    assert item["attributes"] == [
        {
            "attribute_id": size.pk,
            "attribute_value_id": medium.pk,
            "attribute_name": "Size",
            "attribute_value_name": "M",
        }
    ]
    assert item["cart_storage"][0]["attribute_value_name"] == "M"


def test_variant_name_and_price_win_over_the_product(world, seller, shop):
    p = make_product(world, seller, shop, "Tee", price="40")
    variant = ProductVariant.objects.create(product=p, price="55", quantity=9)
    ProductVariantDescription.objects.create(
        variant=variant, product=p, country=world["india"], language=world["en"], product_name="Tee Large"
    )
    add(p, product_variants=variant.pk, quantity=2)
    item = read()["records"]["cart"][0]["cart_item"]
    assert item["product_name"] == "Tee Large" and item["original_price"] == "55.00"
    assert read()["order_detials"]["sub_total"] == "110.00"


def test_recurring_discount_numbers_come_from_the_real_offer_not_from_the_browser(world, seller, shop):
    p = make_product(world, seller, shop, "Coffee", price="100")
    me = make_user()
    client = signed_in(me)
    add(p, client, quantity=2)
    promo = RecurringPromo.objects.create(
        name="Monthly",
        start_date=date.today(),
        value=15,
        type="percentage",
        firstvalue=30,
        firsttype="percentage",
        recurrence="1",
        status="active",
        product_json=f"[{p.pk}]",
    )
    forged = {
        "product_id": p.pk,
        "is_recurrence": True,
        "recurring_promo_id": promo.pk,
        "first_order_value": 100,
        "first_order_type": "percentage",
    }
    totals = read(client, is_recurrence=True, recurrence_details=[forged])["order_detials"]
    assert totals["is_recurring"] is True and totals["discounts"] == "60.00"  # 30%, not the forged 100%
    assert totals["recurring_details"][0]["first_order_value"] == 30.0
    # a promo that does not list the product, an inactive one, and no promo id at all: no discount
    other = RecurringPromo.objects.create(
        name="Other",
        start_date=date.today(),
        value=50,
        type="percentage",
        firstvalue=50,
        firsttype="percentage",
        recurrence="1",
        status="active",
        product_json="[999999]",
    )
    for detail in (
        {"product_id": p.pk, "is_recurrence": True, "recurring_promo_id": other.pk},
        {"product_id": p.pk, "is_recurrence": True, "first_order_value": 100},
        {"product_id": p.pk, "is_recurrence": True, "recurring_promo_id": 424242},
    ):
        totals = read(client, is_recurrence=True, recurrence_details=[detail])["order_detials"]
        assert totals["discounts"] == "0.00" and totals["is_recurring"] is False
    # after a first purchase the second-order discount (15%) applies
    pay = Payment.objects.create(user=me, amount=1)
    order = Order.objects.create(user=me, payment=pay, amount=1)
    OrderItem.objects.create(order=order, product=p, quantity=1, status="delivered")
    again = [{"product_id": p.pk, "is_recurrence": True, "recurring_promo_id": promo.pk}]
    totals = read(client, is_recurrence=True, recurrence_details=again)["order_detials"]
    assert totals["discounts"] == "30.00"


# ---------------------------------------------------------------- the other writes
def test_quantity_changes_respect_stock_and_ownership(world, seller, shop):
    p = make_product(world, seller, shop, total_quantity=5)
    me, other = make_user(), make_user("other@example.com")
    mine, theirs = signed_in(me), signed_in(other)
    add(p, mine)
    add(p, theirs)
    mine_cart, their_cart = Cart.objects.get(user=me), Cart.objects.get(user=other)
    ok = call(mine, "post", "update-cart-quantity", {"cart_item_id": mine_cart.pk, "quantity": 3}).json()
    assert ok == {"status": True, "message": "Quantity has updated successfully.", "code": 200}
    assert CartItem.objects.get(cart=mine_cart).quantity == 3
    too_many = call(mine, "post", "update-cart-quantity", {"cart_item_id": mine_cart.pk, "quantity": 6}).json()
    assert too_many["status"] is False and too_many["message"] == "Product is out of stock"
    foreign = call(mine, "post", "update-cart-quantity", {"cart_item_id": their_cart.pk, "quantity": 4}).json()
    assert foreign["status"] is False and CartItem.objects.get(cart=their_cart).quantity == 1
    for bad in (0, -2, "x"):
        assert (
            call(mine, "post", "update-cart-quantity", {"cart_item_id": mine_cart.pk, "quantity": bad}).json()["status"]
            is False
        )
    assert (
        call(mine, "post", "update-cart-quantity", {"quantity": 2}).json()["message"]
        == "The cart item id field is required."
    )
    # a variant with less stock than the product wins
    variant = ProductVariant.objects.create(product=p, price="9", quantity=2)
    CartItem.objects.filter(cart=mine_cart).update(product_variants=variant.pk)
    assert (
        call(mine, "post", "update-cart-quantity", {"cart_item_id": mine_cart.pk, "quantity": 3}).json()["status"]
        is False
    )


def test_guest_quantity_changes_touch_only_that_guests_cart(world, seller, shop):
    p = make_product(world, seller, shop)
    add(p)
    add(p, unique_id=GUEST_B)
    a, b = Cart.objects.get(unique_id=GUEST_A), Cart.objects.get(unique_id=GUEST_B)
    assert (
        call(GUEST, "post", "update-cart-quantity", {"cart_item_id": b.pk, "quantity": 4, "unique_id": GUEST_A}).json()[
            "status"
        ]
        is False
    )
    assert (
        call(GUEST, "post", "update-cart-quantity", {"cart_item_id": a.pk, "quantity": 4, "unique_id": GUEST_A}).json()[
            "status"
        ]
        is True
    )
    assert TempCartItem.objects.get(cart=a).quantity == 4 and TempCartItem.objects.get(cart=b).quantity == 1


def test_ticking_a_line_works_only_on_your_own_and_never_for_guests(world, seller, shop):
    p = make_product(world, seller, shop)
    me, other = make_user(), make_user("other@example.com")
    add(p, signed_in(me))
    add(p, signed_in(other))
    mine, theirs = CartItem.objects.get(cart__user=me), CartItem.objects.get(cart__user=other)
    client = signed_in(me)
    assert (
        call(client, "post", "update-cart-item", {"cart_item_id": mine.pk, "checkout": "false"}).json()["status"]
        is True
    )
    mine.refresh_from_db()
    assert mine.checkout is False
    assert (
        call(client, "post", "update-cart-item", {"cart_item_id": theirs.pk, "checkout": False}).json()["status"]
        is False
    )
    theirs.refresh_from_db()
    assert theirs.checkout is True
    add(p)
    guest_line = TempCartItem.objects.get()
    refused = call(
        GUEST, "post", "update-cart-item", {"cart_item_id": guest_line.pk, "checkout": False, "unique_id": GUEST_A}
    ).json()
    assert refused["status"] is False


def test_deleting_a_line_removes_it_but_never_somebody_elses(world, seller, shop):
    p = make_product(world, seller, shop)
    me, other = make_user(), make_user("other@example.com")
    add(p, signed_in(me))
    add(p, signed_in(other))
    mine, theirs = Cart.objects.get(user=me), Cart.objects.get(user=other)
    client = signed_in(me)
    foreign = call(client, "delete", f"delete-cart-item/{theirs.pk}").json()
    assert foreign["status"] is False and Cart.objects.filter(pk=theirs.pk).exists()
    done = call(client, "delete", f"delete-cart-item/{mine.pk}").json()
    assert done == {"status": True, "message": "Cart item has been deleted successfully.", "code": 200}
    assert not Cart.objects.filter(pk=mine.pk).exists() and not CartItem.objects.filter(cart_id=mine.pk).exists()
    assert call(client, "delete", "delete-cart-item/999999").json()["status"] is False
    # a guest cannot delete a signed-in shopper's line, nor another guest's
    assert call(GUEST, "delete", f"delete-cart-item/{theirs.pk}", {"unique_id": GUEST_A}).json()["status"] is False
    add(p, unique_id=GUEST_B)
    guest_cart = Cart.objects.get(unique_id=GUEST_B)
    assert call(GUEST, "delete", f"delete-cart-item/{guest_cart.pk}", {"unique_id": GUEST_A}).json()["status"] is False
    assert call(GUEST, "delete", f"delete-cart-item/{guest_cart.pk}?unique_id={GUEST_B}").json()["status"] is True
    assert not TempCartItem.objects.exists() or TempCartItem.objects.filter(cart_id=guest_cart.pk).count() == 0


def test_the_cart_badge_counts_lines_not_pieces_and_skips_saved_ones(world, seller, shop):
    p, q = make_product(world, seller, shop, "One"), make_product(world, seller, shop, "Two")
    add(p, quantity=5)
    add(q)
    count = lambda: call(GUEST, "post", "get-total-cart-count", {"unique_id": GUEST_A}).json()  # noqa: E731
    assert count() == {"status": True, "count": 2, "code": 200}
    cart = Cart.objects.get(tempcartitem__product=q)
    call(GUEST, "post", "move-to-save-for-later", {"cart_id": cart.pk, "unique_id": GUEST_A})
    assert count()["count"] == 1
    empty = Cart.objects.create(unique_id=GUEST_A)  # a cart without a line is no line
    assert count()["count"] == 1 and empty.pk
    me = make_user()
    assert call(signed_in(me), "post", "get-total-cart-count", {"user_id": 99999}).json()["count"] == 0
    assert call(GUEST, "post", "get-total-cart-count", {}).json()["status"] is False


def test_save_for_later_round_trip_and_ownership(world, seller, shop):
    p = make_product(world, seller, shop)
    me, other = make_user(), make_user("other@example.com")
    client = signed_in(me)
    add(p, client)
    add(p, signed_in(other))
    mine, theirs = Cart.objects.get(user=me), Cart.objects.get(user=other)
    moved = call(client, "post", "move-to-save-for-later", {"cart_id": mine.pk}).json()
    assert moved["status"] is True and moved["records"] == {"cart_id": mine.pk, "is_saved_for_later": 1}
    assert moved["message"] == "Product moved to save for later."
    assert (
        call(client, "post", "move-to-save-for-later", {"cart_id": mine.pk}).json()["status"] is False
    )  # already saved
    assert read(client)["records"]["cart"] == []
    shelf = call(client, "post", "get-save-for-later", {}).json()
    assert [r["id"] for r in shelf["records"]["cart"]] == [mine.pk] and shelf["records"]["cart"][0][
        "is_saved_for_later"
    ] == 1
    assert call(client, "post", "move-save-for-later-to-cart", {"cart_id": theirs.pk}).json()["status"] is False
    back = call(client, "post", "move-save-for-later-to-cart", {"cart_id": mine.pk}).json()
    assert (
        back["records"] == {"cart_id": mine.pk, "is_saved_for_later": 0} and back["message"] == "Product moved to cart."
    )
    assert call(client, "post", "move-to-save-for-later", {}).json()["message"] == "The cart id field is required."
    foreign = call(client, "post", "move-to-save-for-later", {"cart_id": theirs.pk}).json()
    assert foreign["status"] is False and Cart.objects.get(pk=theirs.pk).is_saved_for_later == 0


def test_a_products_hidden_after_it_was_added_still_show_but_cannot_be_added_again(world, seller, shop):
    p = make_product(world, seller, shop, "Fading")
    add(p)
    p.status = False
    p.save()
    assert read()["records"]["cart"][0]["cart_item"]["product_name"] == "Fading"
    assert add(p).json()["status"] is False


def test_signing_in_carries_the_guest_cart_over(world, seller, shop):
    from apps.accounts.models import User

    p = make_product(world, seller, shop)
    add(p, quantity=2)
    user = User.objects.create(email="login@example.com", user_type="user", status=1, country_id=1)
    user.set_password("Passw0rd!x")
    user.save()
    login = call(
        GUEST, "post", "user_login", {"email": "login@example.com", "password": "Passw0rd!x", "unique_id": GUEST_A}
    )
    assert login.status_code == 200
    token = login.json()["data"]["access_token"] if "data" in login.json() else login.json()["access_token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    cart = read(client)["records"]["cart"]
    assert len(cart) == 1 and cart[0]["cart_item"]["quantity"] == 2


# ---------------------------------------------------------------- review findings
def test_adding_beyond_stock_is_refused_like_changing_the_quantity(world, seller, shop):
    p = make_product(world, seller, shop, total_quantity=3)
    assert add(p, quantity=2).json()["status"] is True
    refused = add(p, quantity=2).json()  # 2 + 2 > 3
    assert refused["message"] == "Product is out of stock" and TempCartItem.objects.get().quantity == 2


def test_junk_entries_in_big_lists_are_not_walked(world, seller, shop):
    import time

    p = make_product(world, seller, shop)
    started = time.monotonic()
    call(
        GUEST,
        "post",
        "save-cart",
        {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": GUEST_A, "selected_attribute": [{}] * 300_000},
    )
    call(GUEST, "post", "get-cart", {"unique_id": GUEST_A, "is_recurrence": True, "recurrence_details": [1] * 300_000})
    call(signed_in(make_user()), "post", "shopping/list/reorder", {"shopping_list_id": 1, "products": "a," * 500_000})
    assert time.monotonic() - started < 3


def test_signing_in_merges_into_the_cart_not_the_shelf_and_leaves_no_empty_cart(world, seller, shop):
    from apps.shopping.guest_merge import merge_guest_shopping

    p = make_product(world, seller, shop)
    me = make_user()
    add(p, signed_in(me))  # a line in the cart
    add(p, quantity=2)  # the guest buys the same product
    own = Cart.objects.get(user=me)
    saved = Cart.objects.create(user=me, is_saved_for_later=1)
    CartItem.objects.create(cart=saved, product=p, quantity=1, price="1.00")
    merge_guest_shopping(GUEST_A, me)
    assert CartItem.objects.get(cart=own).quantity == 3
    assert CartItem.objects.get(cart=saved).quantity == 1  # the shelf is not touched
    assert Cart.objects.filter(user=me).count() == 2 and not Cart.objects.filter(unique_id=GUEST_A).exists()


def test_the_old_cart_page_calls_for_guests_work_only_when_the_compat_switch_is_on(world, seller, shop, settings):
    p = make_product(world, seller, shop)
    add(p)
    add(p, signed_in(make_user()))
    guest_cart, user_cart = Cart.objects.get(unique_id=GUEST_A), Cart.objects.get(user__isnull=False)
    no_id = {"cart_item_id": guest_cart.pk, "quantity": 3}
    assert call(GUEST, "post", "update-cart-quantity", no_id).json()["status"] is False  # safe by default
    assert call(GUEST, "delete", f"delete-cart-item/{guest_cart.pk}").json()["status"] is False
    settings.GUEST_CART_BY_NUMBER = True
    assert call(GUEST, "post", "update-cart-quantity", no_id).json()["status"] is True
    assert TempCartItem.objects.get(cart=guest_cart).quantity == 3
    # even then: never a signed-in shopper's cart, and a wrong guest id is still refused
    assert (
        call(GUEST, "post", "update-cart-quantity", {"cart_item_id": user_cart.pk, "quantity": 2}).json()["status"]
        is False
    )
    assert call(GUEST, "delete", f"delete-cart-item/{user_cart.pk}").json()["status"] is False
    assert call(GUEST, "post", "update-cart-quantity", no_id | {"unique_id": GUEST_B}).json()["status"] is False
    assert call(GUEST, "delete", f"delete-cart-item/{guest_cart.pk}").json()["status"] is True
    assert Cart.objects.filter(user=user_cart.user).exists()


# ---------------------------------------------------------------- one country at a time
PANAMA = {"HTTP_COUNTRY_ID": "2"}


def _panama_product(world, seller, shop, name="Panama Hat"):
    p = make_product(world, seller, shop, name)
    p.country_id = 2
    p.save(update_fields=["country_id"])
    return p


def add_in_panama(product, quantity=1):
    body = {"product_id": product.pk, "quantity": quantity, "price": "1", "unique_id": GUEST_A}
    return call(GUEST, "post", "save-cart", body, **PANAMA)


def _names(client, **headers):
    body = call(client, "post", "get-cart", {"unique_id": GUEST_A}, **headers).json()
    return sorted(row["cart_item"]["product_name"] for row in body["records"]["cart"])


def test_the_cart_shows_only_the_products_of_the_shoppers_country(world, seller, shop):
    india, panama = make_product(world, seller, shop, "India Shirt"), _panama_product(world, seller, shop)
    add(india)  # added while India is selected
    add_in_panama(panama)
    assert _names(GUEST) == ["India Shirt"]
    assert _names(GUEST, **PANAMA) == ["Panama Hat"]
    assert Cart.objects.filter(unique_id=GUEST_A).count() == 2  # nothing was removed, the other line only waits


def test_the_cart_totals_count_only_the_shoppers_country(world, seller, shop):
    india, panama = make_product(world, seller, shop, "India Shirt", price="100"), _panama_product(world, seller, shop)
    add(india, quantity=2)
    add_in_panama(panama, quantity=3)
    details = call(GUEST, "post", "get-cart", {"unique_id": GUEST_A}).json()["order_detials"]
    assert details["sub_total"] == "200.00"
    only_panama = call(GUEST, "post", "get-cart", {"unique_id": GUEST_A}, **PANAMA).json()["order_detials"]
    assert only_panama["sub_total"] != details["sub_total"] and only_panama["sub_total"] == "300.00"


def test_the_cart_badge_counts_only_the_shoppers_country(world, seller, shop):
    india, panama = make_product(world, seller, shop, "India Shirt"), _panama_product(world, seller, shop)
    add(india)
    add_in_panama(panama)

    def count(**headers):
        return call(GUEST, "post", "get-total-cart-count", {"unique_id": GUEST_A}, **headers).json()["count"]

    assert count() == 1 and count(**PANAMA) == 1


def test_a_user_cart_is_split_by_country_too(world, seller, shop):
    me = make_user()
    client = signed_in(me)
    india, panama = make_product(world, seller, shop, "India Shirt"), _panama_product(world, seller, shop)
    for product, headers in ((india, {}), (panama, PANAMA)):
        call(client, "post", "save-cart", {"product_id": product.pk, "quantity": 1, "price": "1"}, **headers)

    def names(**headers):
        rows = call(client, "post", "get-cart", {}, **headers).json()["records"]["cart"]
        return sorted(r["cart_item"]["product_name"] for r in rows)

    assert names() == ["India Shirt"] and names(**PANAMA) == ["Panama Hat"]
