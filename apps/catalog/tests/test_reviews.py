"""Storefront Phase 5, product reviews: only buyers review, only their own review changes, input is bounded."""

import json

import pytest
from rest_framework.test import APIClient

from apps.catalog.models import Category, CategoryDescription, ProductCategoryMapping, Review
from apps.orders.tests.test_customer_orders import place
from apps.shopping.tests.conftest import call, make_product, make_user, signed_in

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def review_body(product, **fields):
    return {
        "product_id": product.pk,
        "title": "Great",
        "description": "Works well",
        "rating": 5,
        "username": "Rita",
        **fields,
    }


def buyer_of(world, seller, shop, status="delivered", **fields):
    me = make_user("me@example.com", first_name="Rita", last_name="Roy")
    product = make_product(world, seller, shop, **fields)
    place(me, product, status=status)
    return me, product


def test_review_calls_need_a_signed_in_shopper(world):
    assert call(GUEST, "get", "get/user_review/1").status_code == 401
    assert call(GUEST, "post", "product/review/add", {}).status_code == 401


def test_a_shopper_who_never_received_the_product_cannot_review_it(world, seller, shop):
    me = make_user("me@example.com")
    product = make_product(world, seller, shop)
    body = call(signed_in(me), "post", "product/review/add", review_body(product)).json()
    assert body["status"] is False and body["message"] == "User did not purchase this product"
    place(me, product, status="ordered")  # ordered but not delivered yet
    assert call(signed_in(me), "post", "product/review/add", review_body(product)).json()["status"] is False
    assert Review.objects.count() == 0
    page = call(signed_in(me), "get", f"get/user_review/{product.pk}").json()
    assert page["status"] is False and page["review_status"] is False


def test_add_then_read_back_the_review_with_the_purchase(world, seller, shop):
    me, product = buyer_of(world, seller, shop, name="Coffee")
    category = Category.objects.create()
    CategoryDescription.objects.create(
        category=category, language=world["en"], category_name="Drinks", description="d", features='["Taste","Price"]'
    )
    ProductCategoryMapping.objects.create(product=product, category=category)
    client = signed_in(me)
    added = call(
        client,
        "post",
        "product/review/add",
        review_body(
            product,
            image=["https://x.test/a.png", "reviews/b.png"],
            video=["https://x.test/v.mp4"],
            feature_rating=[{"name": "Taste", "rating": 4}, {"name": "Price", "rating": "3"}],
        ),
    ).json()
    assert added == {"status": True, "message": "Review has been added successfully.", "code": 200}
    saved = Review.objects.get()
    assert (saved.user_id, saved.rating, saved.language_id) == (me.pk, "5", 1)
    assert json.loads(saved.image) == ["https://x.test/a.png", "reviews/b.png"]
    page = call(client, "get", f"get/user_review/{product.pk}").json()
    assert page["status"] is True and page["review_status"] is True and page["total_counts"] == 1
    assert page["username"] == "Rita Roy"
    assert page["category_features"] == [{"name": "Taste", "rating": 0}, {"name": "Price", "rating": 0}]
    assert page["order_detail"]["product_name"] == "Coffee" and page["order_detail"]["store_name"] == "Shop"
    review = page["reviews"][0]
    assert review["description"] == "Works well" and review["image"][0] == "https://x.test/a.png"
    assert review["feature_rating"] == [{"name": "Taste", "rating": 4}, {"name": "Price", "rating": 3}]


def test_a_variant_purchase_counts_for_the_product(world, seller, shop):
    me = make_user("me@example.com")
    parent = make_product(world, seller, shop, name="Shirt")
    variant = make_product(world, seller, shop, name="Shirt L", product_variant=str(parent.pk))
    place(me, variant, status="picked up")
    body = call(signed_in(me), "post", "product/review/add", review_body(parent)).json()
    assert body["status"] is True


def test_reviewing_again_updates_the_same_review_instead_of_adding_a_second(world, seller, shop):
    me, product = buyer_of(world, seller, shop)
    client = signed_in(me)
    call(client, "post", "product/review/add", review_body(product))
    again = call(client, "post", "product/review/add", review_body(product, rating=2, title="Changed")).json()
    assert again["message"] == "Review has been updated successfully."
    assert Review.objects.count() == 1 and Review.objects.get().rating == "2"
    edit = call(client, "post", "product/review/add", review_body(product, review_id=Review.objects.get().pk, rating=3))
    assert edit.json()["status"] is True and Review.objects.get().rating == "3"


def test_somebody_elses_review_cannot_be_changed(world, seller, shop):
    me, product = buyer_of(world, seller, shop)
    other = make_user("o@example.com")
    place(other, product, status="delivered")
    call(signed_in(other), "post", "product/review/add", review_body(product, title="Theirs"))
    theirs = Review.objects.get(user=other)
    body = call(
        signed_in(me), "post", "product/review/add", review_body(product, review_id=theirs.pk, title="Mine")
    ).json()
    assert body["status"] is False and body["message"] == "Review not found."
    assert Review.objects.get(pk=theirs.pk).title == "Theirs"
    gone = call(signed_in(me), "post", "product/review/add", review_body(product, review_id=999999)).json()
    assert gone["message"] == "Review not found."


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"rating": 6}, "The rating must be a whole number from 1 to 5."),
        ({"rating": 0.5}, "The rating must be a whole number from 1 to 5."),
        ({"rating": "abc"}, "The rating must be a whole number from 1 to 5."),
        ({"title": ""}, "The title field is required."),
        ({"description": None}, "The description field is required."),
        ({"username": ""}, "The username field is required."),
        ({"title": "x" * 256}, "The title may not be greater than 255 characters."),
        ({"description": "x" * 5001}, "The description may not be greater than 5000 characters."),
        ({"image": ["javascript:alert(1)"]}, "The photo or video links are not valid."),
        ({"video": ["data:text/html,x"]}, "The photo or video links are not valid."),
        ({"image": "not a list"}, "The photo or video links are not valid."),
        ({"image": ["a"] * 11}, "The photo or video links are not valid."),
        ({"feature_rating": [{"name": "Taste", "rating": 9}]}, "The feature ratings are not valid."),
        ({"feature_rating": ["Taste"]}, "The feature ratings are not valid."),
        ({"product_id": "abc"}, "The product id must be an integer."),
    ],
)
def test_bad_input_is_refused_and_nothing_is_saved(world, seller, shop, change, message):
    me, product = buyer_of(world, seller, shop)
    body = call(signed_in(me), "post", "product/review/add", review_body(product, **change)).json()
    assert body["status"] is False and body["message"] == message
    assert Review.objects.count() == 0


def test_messages_come_in_spanish_and_the_review_is_kept_in_that_language(world, seller, shop):
    me, product = buyer_of(world, seller, shop)
    client = signed_in(me)
    es = call(client, "post", "product/review/add", review_body(product, rating=9, language_code="es")).json()
    assert es["message"] == "La calificación debe ser un número entero del 1 al 5."
    missing = call(client, "post", "product/review/add", {"language_code": "es"}).json()
    assert missing["message"] == "El campo título es obligatorio."
    call(client, "post", "product/review/add", review_body(product, language_code="es"))
    assert Review.objects.get().language_id == 2
    assert call(client, "get", f"get/user_review/{product.pk}", {"language_code": "es"}).json()["total_counts"] == 1
    assert call(client, "get", f"get/user_review/{product.pk}").json()["total_counts"] == 0  # English list is empty


def test_only_the_shoppers_own_reviews_are_listed_and_paged(world, seller, shop):
    me, product = buyer_of(world, seller, shop)
    other = make_user("o@example.com")
    place(other, product, status="delivered")
    call(signed_in(other), "post", "product/review/add", review_body(product, title="Theirs"))
    Review.objects.create(user=me, product=product, language_id=1, title="Old", review="a", rating="4")
    Review.objects.create(user=me, product=product, language_id=1, title="Older", review="b", rating="3")
    Review.objects.create(
        user=me, product=product, language_id=1, title="Gone", review="c", rating="1", is_deleted=True
    )
    page = call(signed_in(me), "get", f"get/user_review/{product.pk}", {"items_per_page": 1, "page": 2}).json()
    assert page["total_counts"] == 2 and [r["title"] for r in page["reviews"]] == ["Old"]
