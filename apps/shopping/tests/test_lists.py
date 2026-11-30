"""Storefront Phase 3, shopping lists: ownership, shapes and the holes of the Laravel code that are closed."""

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.catalog.models import Review
from apps.orders.models import Order, OrderItem
from apps.payments.models import Payment
from apps.shopping.models import SharedShoppingList, ShoppingList, ShoppingListProduct

from .conftest import GUEST_A, GUEST_B, call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def make_list(world, user, name="Mine", primary=0):
    return ShoppingList.objects.create(
        user=user, name=name, is_primary=primary, language=world["en"], country=world["india"]
    )


def put(world, shopping_list, product, user=None, **fields):
    return ShoppingListProduct.objects.create(
        user=user,
        shopping_list=shopping_list,
        product=product,
        language=world["en"],
        created_at=timezone.now(),
        **fields,
    )


# ---------------------------------------------------------------- the lists themselves
def test_every_list_call_needs_a_signed_in_shopper(world):
    for method, url in (
        ("get", "shopping/list"),
        ("post", "shopping/list/create"),
        ("post", "shopping/list/update/1"),
        ("delete", "shopping/list/delete/1"),
        ("post", "shopping/list/product/list"),
        ("delete", "remove_item_from_shopping_list/1"),
        ("delete", "remove_item_from_shopping_list/1/1"),
        ("post", "shopping/list/reorder"),
        ("post", "shopping/list/set_comment_proirity_needs_has"),
    ):
        assert call(GUEST, method, url, {}).status_code == 401, url


def test_create_update_list_and_delete_a_list(world):
    me = make_user()
    client = signed_in(me)
    first = call(client, "post", "shopping/list/create", {"name": " Groceries ", "is_primary": 1}).json()
    assert first["status"] is True and first["message"] == "List has been created successfully."
    assert ShoppingList.objects.get(pk=first["shopping_list_id"]).name == "Groceries"
    second = call(client, "post", "shopping/list/create", {"name": "Party", "is_primary": "1"}).json()
    primary = dict(ShoppingList.objects.filter(user=me).values_list("name", "is_primary"))
    assert primary == {"Groceries": 0, "Party": 1}  # one primary list
    updated = call(
        client, "post", f"shopping/list/update/{first['shopping_list_id']}", {"name": "Food", "is_primary": 1}
    ).json()
    assert updated["message"] == "List has been updated successfully."
    assert dict(ShoppingList.objects.filter(user=me).values_list("name", "is_primary")) == {"Food": 1, "Party": 0}
    gone = call(client, "delete", f"shopping/list/delete/{second['shopping_list_id']}").json()
    assert gone["message"] == "List has been deleted successfully."
    assert ShoppingList.objects.get(pk=second["shopping_list_id"]).is_deleted is True


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "The name field is required."),
        ({"name": ""}, "The name field is required."),
        ({"name": 5}, "The name must be a string."),
        ({"name": "x" * 300}, "The name may not be greater than 255 characters."),
    ],
)
def test_list_names_are_validated(world, body, message):
    assert call(signed_in(make_user()), "post", "shopping/list/create", body).json() == {
        "status": False,
        "message": message,
        "code": 200,
    }


def test_nobody_can_rename_delete_or_reorder_another_shoppers_list(world, seller, shop):
    me, other = make_user(), make_user("other@example.com")
    theirs = make_list(world, other, "Theirs", 1)
    p = make_product(world, seller, shop)
    put(world, theirs, p, other)
    client = signed_in(me)
    assert call(client, "post", f"shopping/list/update/{theirs.pk}", {"name": "Hacked"}).json()["status"] is False
    assert call(client, "delete", f"shopping/list/delete/{theirs.pk}").json()["status"] is False
    assert (
        call(client, "post", "shopping/list/reorder", {"shopping_list_id": theirs.pk, "products": str(p.pk)}).json()[
            "status"
        ]
        is False
    )
    detail = {"shopping_list_id": theirs.pk, "product_id": p.pk, "priority": "High"}
    assert call(client, "post", "shopping/list/set_comment_proirity_needs_has", detail).json()["status"] is False
    assert call(client, "delete", f"remove_item_from_shopping_list/{p.pk}/{theirs.pk}").json()["status"] is False
    assert call(client, "post", "shopping/list/product/list", {"shopping_list_id": theirs.pk}).json()["status"] is False
    theirs.refresh_from_db()
    assert theirs.name == "Theirs" and theirs.is_deleted is False and theirs.is_primary == 1
    assert ShoppingListProduct.objects.filter(shopping_list=theirs, is_deleted=False).count() == 1
    assert call(client, "post", "shopping/list/create", {"name": "Mine"}).json()["status"] is True
    assert ShoppingList.objects.filter(user=other).count() == 1  # create never touched the other shopper's lists


def test_the_list_overview_counts_products_searches_and_sorts_safely(world, seller, shop):
    me, other = make_user(), make_user("other@example.com")
    a, b = make_list(world, me, "Apples", 1), make_list(world, me, "Zebra")
    make_list(world, other, "Not mine")
    gone = make_list(world, me, "Deleted")
    ShoppingList.objects.filter(pk=gone.pk).update(is_deleted=True)
    shirt, hat = make_product(world, seller, shop, "Red Shirt"), make_product(world, seller, shop, "Green Hat")
    put(world, a, shirt, me)
    put(world, a, hat, me)
    put(world, b, hat, me)
    put(world, b, shirt, me, is_deleted=True)  # a removed product is not counted
    client = signed_in(me)
    rows = call(client, "get", "shopping/list").json()["records"]
    assert {r["name"]: r["item"] for r in rows} == {"Apples": 2, "Zebra": 1}
    assert set(rows[0]) == {
        "id",
        "is_primary",
        "user_id",
        "unique_id",
        "name",
        "country_id",
        "language_id",
        "is_deleted",
        "created_at",
        "updated_at",
        "item",
    }
    names = lambda **q: [r["name"] for r in call(client, "get", "shopping/list", q).json()["records"]]  # noqa: E731
    assert names(sort_by="name", order_by="asc") == ["Apples", "Zebra"] and names(sort_by="name", order_by="desc") == [
        "Zebra",
        "Apples",
    ]
    assert names(sort_by="item", order_by="asc") == ["Zebra", "Apples"]
    searched = call(client, "get", "shopping/list", {"search": "shirt"}).json()["records"]
    assert [r["name"] for r in searched] == ["Apples"] and searched[0]["matched_products"] == ["Red Shirt"]
    assert names(keyword="zeb") == ["Zebra"]
    assert (
        names(sort_by="name; DROP TABLE shopping_list", order_by="sideways")
        and call(client, "get", "shopping/list", {"search": "%"}).status_code == 200
    )


# ---------------------------------------------------------------- products in lists
def test_adding_a_product_uses_the_primary_list_creates_one_when_missing_and_never_duplicates(world, seller, shop):
    p = make_product(world, seller, shop, "Red Shirt")
    me = make_user()
    client = signed_in(me)
    first = call(client, "post", "shopping/list/product/create", {"product_id": p.pk, "keyword": "shirt"}).json()
    assert (
        first["status"] is True
        and first["shopping_list_name"] == "Pantheia List"
        and first["product_name"] == "Red Shirt"
    )
    assert first["message"] == "Product has been added into your shopping list."
    created = ShoppingList.objects.get(user=me)
    assert created.is_primary == 1
    call(client, "post", "shopping/list/product/create", {"product_id": p.pk})
    assert ShoppingListProduct.objects.filter(shopping_list=created).count() == 1
    mine = make_list(world, me, "Second")
    second = call(
        client, "post", "shopping/list/product/create", {"product_id": p.pk, "shopping_list_id": mine.pk}
    ).json()
    assert second["shopping_list_name"] == "Second"
    assert ShoppingListProduct.objects.get(shopping_list=mine).user_id == me.pk
    es = call(client, "post", "shopping/list/product/create?language_code=es", {"product_id": p.pk}).json()
    assert es["product_name"] == "Red Shirt (es)" and es["message"].startswith("El producto")


def test_a_removed_product_comes_back_when_added_again(world, seller, shop):
    p = make_product(world, seller, shop)
    me = make_user()
    listing = make_list(world, me, "L", 1)
    put(world, listing, p, me, is_deleted=True)
    call(signed_in(me), "post", "shopping/list/product/create", {"product_id": p.pk})
    assert ShoppingListProduct.objects.get(shopping_list=listing).is_deleted is False


def test_adding_refuses_other_peoples_lists_and_products_not_on_sale(world, seller, shop):
    me, other = make_user(), make_user("other@example.com")
    theirs = make_list(world, other, "Theirs", 1)
    p, draft = make_product(world, seller, shop, "A"), make_product(world, seller, shop, "B", status=False)
    client = signed_in(me)
    foreign = call(
        client, "post", "shopping/list/product/create", {"product_id": p.pk, "shopping_list_id": theirs.pk}
    ).json()
    assert foreign == {"status": False, "message": "Shopping list not found.", "code": 200}
    assert (
        call(client, "post", "shopping/list/product/create", {"product_id": draft.pk}).json()["message"]
        == "Product not found."
    )
    assert (
        call(client, "post", "shopping/list/product/create", {"product_id": 999999}).json()["message"]
        == "Product not found."
    )
    assert (
        call(client, "post", "shopping/list/product/create", {}).json()["message"]
        == "The product id field is required."
    )
    assert (
        call(client, "post", "shopping/list/product/create", {"product_id": p.pk, "shopping_list_id": "abc"}).json()[
            "status"
        ]
        is False
    )
    assert not ShoppingListProduct.objects.exists()
    # a client-sent user_id never decides whose list it is
    call(client, "post", "shopping/list/product/create", {"product_id": p.pk, "user_id": other.pk})
    assert (
        ShoppingListProduct.objects.get().user_id == me.pk
        and not ShoppingListProduct.objects.filter(shopping_list=theirs).exists()
    )


def test_a_guest_has_a_guest_list_that_only_that_guest_can_use(world, seller, shop):
    p = make_product(world, seller, shop)
    added = call(GUEST, "post", "shopping/list/product/create", {"product_id": p.pk, "unique_id": GUEST_A}).json()
    assert added["status"] is True and added["shopping_list_name"] == "Pantheia List"
    guest_list = ShoppingList.objects.get()
    assert guest_list.unique_id == GUEST_A and guest_list.user_id is None
    assert (
        call(GUEST, "post", "shopping/list/product/create", {"product_id": p.pk}).json()["message"]
        == "unique id field is required"
    )
    other = call(
        GUEST,
        "post",
        "shopping/list/product/create",
        {"product_id": p.pk, "unique_id": GUEST_B, "shopping_list_id": guest_list.pk},
    ).json()
    assert other["message"] == "Shopping list not found."


def test_the_cart_add_also_fills_the_guests_list(world, seller, shop):
    p = make_product(world, seller, shop)
    call(GUEST, "post", "save-cart", {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": GUEST_A})
    call(GUEST, "post", "save-cart", {"product_id": p.pk, "quantity": 1, "price": 1, "unique_id": GUEST_A})
    row = ShoppingListProduct.objects.get()
    assert row.unique_id == GUEST_A and row.shopping_list.name == "Pantheia List"


def test_the_products_of_a_list_have_the_laravel_shape_and_page(world, seller, shop):
    me = make_user()
    listing = make_list(world, me, "Basket", 1)
    names = ["Alpha", "Bravo", "Charlie"]
    products = [make_product(world, seller, shop, n, price=str(10 * (i + 1))) for i, n in enumerate(names)]
    for i, p in enumerate(products):
        put(
            world,
            listing,
            p,
            me,
            keyword="k",
            comment="note" if i == 0 else None,
            priority="2" if i == 0 else None,
            needs=i,
            has=1,
            products_order=i,
        )
    hidden = make_product(world, seller, shop, "Hidden", status=False)
    put(world, listing, hidden, me, products_order=9)
    Review.objects.create(
        user=make_user("r@example.com"), product=products[0], language=world["en"], review="Good", rating="4"
    )
    pay = Payment.objects.create(user=me, amount=1)
    order = Order.objects.create(user=me, payment=pay, amount=1, language=world["en"], country=world["india"])
    OrderItem.objects.create(order=order, product=products[1], quantity=1, status="delivered")
    client = signed_in(me)
    body = call(client, "post", "shopping/list/product/list", {"shopping_list_id": listing.pk}).json()
    assert body["status"] is True and body["shopping_list_name"] == "Basket" and body["is_primary"] == 1
    assert [r["product_name"] for r in body["records"]] == names  # the order the shopper arranged
    assert body["paginate"] == [{"total_records": 3, "current_page_records": 3}] and body["estimated_total"] == 60.0
    first = body["records"][0]
    assert (
        first["shopping_list_id"] == listing.pk
        and first["shopping_list_comment"] == "note"
        and first["shopping_list_priority"] == "2"
    )
    assert first["shopping_list_needs"] == 0 and first["shopping_list_has"] == 1 and first["keyword"] == "k"
    assert first["avg_rating"] == 4.0 and first["total_review"] == 1 and first["stock"] == "In stock"
    assert first["hasPurchased"] is False and body["records"][1]["hasPurchased"] is True
    assert first["store"][0]["store_address"][0]["store_name"] == "Shop" and first[
        "added_at"
    ] == timezone.now().strftime("%b %d, %Y")
    assert first["price"] == "10.00" and first["special_price"] == "10.00" and "app_web_url" in body
    page = call(
        client, "post", "shopping/list/product/list", {"shopping_list_id": listing.pk, "per_page": 2, "page": 2}
    ).json()
    assert [r["product_name"] for r in page["records"]] == ["Charlie"] and page["paginate"] == [
        {"total_records": 3, "current_page_records": 1}
    ]
    found = call(
        client, "post", "shopping/list/product/list", {"shopping_list_id": listing.pk, "keyword": "brav"}
    ).json()
    assert [r["product_name"] for r in found["records"]] == ["Bravo"]
    dear = call(
        client,
        "post",
        "shopping/list/product/list",
        {"shopping_list_id": listing.pk, "sort_by": "price", "order_by": "desc"},
    ).json()
    assert [r["product_name"] for r in dear["records"]] == ["Charlie", "Bravo", "Alpha"]
    review_sort = call(
        client,
        "post",
        "shopping/list/product/list",
        {"shopping_list_id": listing.pk, "sort_by": "customer_review", "order_by": "desc"},
    ).json()
    assert review_sort["records"][0]["product_name"] == "Alpha"
    safe = call(
        client,
        "post",
        "shopping/list/product/list",
        {
            "shopping_list_id": listing.pk,
            "sort_by": "1; DROP TABLE x",
            "per_page": "9999999",
            "lat": "1; select 1",
            "lng": "x",
        },
    )
    assert safe.status_code == 200 and safe.json()["status"] is True
    assert (
        call(client, "post", "shopping/list/product/list", {}).json()["message"]
        == "The shopping list id field is required."
    )


def test_an_empty_list_answers_with_its_name_and_no_records(world):
    me = make_user()
    listing = make_list(world, me, "Empty")
    body = call(signed_in(me), "post", "shopping/list/product/list", {"shopping_list_id": listing.pk}).json()
    assert body["records"] == [] and body["shopping_list_name"] == "Empty" and body["estimated_total"] == 0
    assert body["paginate"] == [{"total_records": 0, "current_page_records": 0}]


def test_a_list_shared_with_your_email_can_be_read_but_not_changed(world, seller, shop):
    me, owner = make_user("friend@example.com"), make_user("owner@example.com")
    shared = make_list(world, owner, "Wedding", 1)
    p = make_product(world, seller, shop)
    put(world, shared, p, owner)
    client = signed_in(me)
    assert call(client, "post", "shopping/list/product/list", {"shopping_list_id": shared.pk}).json()["status"] is False
    SharedShoppingList.objects.create(
        user=owner,
        shopping_list=shared,
        email="FRIEND@example.com",
        created_at=timezone.now().date(),
        updated_at=timezone.now(),
    )
    body = call(client, "post", "shopping/list/product/list", {"shopping_list_id": shared.pk}).json()
    assert body["status"] is True and [r["id"] for r in body["records"]] == [p.pk]
    assert call(client, "delete", f"remove_item_from_shopping_list/{p.pk}/{shared.pk}").json()["status"] is False
    assert call(client, "post", f"shopping/list/update/{shared.pk}", {"name": "Mine now"}).json()["status"] is False


def test_removing_a_product_from_a_named_list_or_from_the_primary_one(world, seller, shop):
    me = make_user()
    primary, extra = make_list(world, me, "Main", 1), make_list(world, me, "Extra")
    p = make_product(world, seller, shop, "Red Shirt")
    put(world, primary, p, me)
    put(world, extra, p, me)
    client = signed_in(me)
    named = call(client, "delete", f"remove_item_from_shopping_list/{p.pk}/{extra.pk}").json()
    assert named == {
        "status": True,
        "message": "Product has been deleted successfully from Shopping list.",
        "shopping_list_name": "Extra",
        "product_name": "Red Shirt",
        "code": 200,
    }
    assert ShoppingListProduct.objects.filter(shopping_list=primary).count() == 1
    default = call(client, "delete", f"remove_item_from_shopping_list/{p.pk}").json()
    assert default["status"] is True and default["shopping_list_name"] == "Main"
    assert not ShoppingListProduct.objects.exists()
    again = call(client, "delete", f"remove_item_from_shopping_list/{p.pk}").json()
    assert again["status"] is False and again["message"] == "Product not found."
    ShoppingList.objects.filter(pk=primary.pk).update(is_primary=0)
    assert (
        call(client, "delete", f"remove_item_from_shopping_list/{p.pk}").json()["message"] == "Shopping list not found."
    )


def test_comment_priority_needs_and_has_are_saved_on_the_product_row(world, seller, shop):
    me = make_user()
    listing = make_list(world, me, "L", 1)
    p = make_product(world, seller, shop)
    row = put(world, listing, p, me)
    client = signed_in(me)
    url = "shopping/list/set_comment_proirity_needs_has"
    base = {"shopping_list_id": listing.pk, "product_id": p.pk}
    assert (
        call(client, "post", url, base | {"priority": "High", "comment": " buy soon ", "needs": 3, "has": "1"}).json()[
            "status"
        ]
        is True
    )
    row.refresh_from_db()
    assert (row.priority, row.comment, row.needs, row.has) == ("1", "buy soon", 3, 1)
    for given, stored in (("Medium", "2"), ("Low", "3"), ("1", "1"), ("4", "4"), ("whatever", "4")):
        call(client, "post", url, base | {"priority": given})
        row.refresh_from_db()
        assert row.priority == stored, given
    assert (row.comment, row.needs, row.has) == (None, 0, 0)
    assert (
        call(client, "post", url, {"shopping_list_id": listing.pk, "product_id": p.pk}).json()["message"]
        == "The priority field is required."
    )
    assert call(client, "post", url, base | {"priority": "x", "needs": "9" * 40}).status_code == 200
    absent = call(client, "post", url, {"shopping_list_id": listing.pk, "product_id": 99999, "priority": "High"}).json()
    assert absent["status"] is False


def test_reordering_changes_the_order_of_the_product_list(world, seller, shop):
    me = make_user()
    listing = make_list(world, me, "L", 1)
    ps = [make_product(world, seller, shop, n) for n in ("One", "Two", "Three")]
    for p in ps:
        put(world, listing, p, me)
    client = signed_in(me)
    wanted = f"{ps[2].pk},{ps[0].pk},{ps[1].pk}"
    done = call(client, "post", "shopping/list/reorder", {"shopping_list_id": listing.pk, "products": wanted}).json()
    assert done["status"] is True and done["message"] == "Shopping list reordered successfully"
    body = call(client, "post", "shopping/list/product/list", {"shopping_list_id": listing.pk}).json()
    assert [r["product_name"] for r in body["records"]] == ["Three", "One", "Two"]
    assert (
        call(
            client, "post", "shopping/list/reorder", {"shopping_list_id": listing.pk, "products": "x,,1;2,99999"}
        ).status_code
        == 200
    )
    assert call(client, "post", "shopping/list/reorder", {}).json()["status"] is False


def test_guest_list_moves_to_the_shopper_on_sign_in(world, seller, shop):
    from apps.accounts.models import User

    p = make_product(world, seller, shop)
    call(GUEST, "post", "shopping/list/product/create", {"product_id": p.pk, "unique_id": GUEST_A})
    user = User.objects.create(email="login@example.com", user_type="user", status=1, country_id=1)
    user.set_password("Passw0rd!x")
    user.save()
    login = call(
        GUEST, "post", "user_login", {"email": "login@example.com", "password": "Passw0rd!x", "unique_id": GUEST_A}
    )
    assert login.status_code == 200
    mine = ShoppingList.objects.get()
    assert mine.user_id == user.pk and mine.unique_id is None
