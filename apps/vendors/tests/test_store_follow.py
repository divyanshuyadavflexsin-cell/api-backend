"""Storefront Phase 5, store follow: own follows only, one row per pair, the holes of Laravel closed."""

import pytest
from rest_framework.test import APIClient

from apps.shopping.tests.conftest import call, make_user, open_store, signed_in
from apps.vendors.follow_services import MAX_FOLLOWED
from apps.vendors.models import Store, StoreAddress, StoreFollower

pytestmark = pytest.mark.django_db
GUEST = APIClient()


def test_every_follow_call_needs_a_signed_in_shopper(world):
    for method, url in (
        ("post", "store/follow"),
        ("post", "store/unfollow"),
        ("get", "store/follow-status"),
        ("get", "user/followed-stores"),
    ):
        assert call(GUEST, method, url, {}).status_code == 401, url


def test_follow_unfollow_and_status_with_counts(world):
    shop = open_store(world)
    me, other = make_user("me@example.com"), make_user("o@example.com")
    first = call(signed_in(me), "post", "store/follow", {"store_id": shop.pk}).json()
    assert first == {
        "status": True,
        "message": "Store followed successfully",
        "data": {"store_id": shop.pk, "is_following": True, "followers_count": 1},
        "code": 200,
    }
    again = call(signed_in(me), "post", "store/follow", {"store_id": shop.pk}).json()
    assert again["data"]["followers_count"] == 1  # one row per pair
    call(signed_in(other), "post", "store/follow", {"store_id": shop.pk})
    status = call(signed_in(me), "get", "store/follow-status", {"store_id": shop.pk}).json()
    assert status["data"] == {"store_id": shop.pk, "is_following": True, "followers_count": 2}
    gone = call(signed_in(me), "post", "store/unfollow", {"store_id": shop.pk}).json()
    assert gone["message"] == "Store unfollowed successfully"
    assert gone["data"] == {"store_id": shop.pk, "is_following": False, "followers_count": 1}
    again = call(signed_in(me), "post", "store/unfollow", {"store_id": shop.pk}).json()
    assert again["status"] is True  # unfollowing twice is harmless
    assert StoreFollower.objects.filter(user=other, store=shop).exists()  # somebody else's follow is untouched


def test_only_an_open_store_can_be_followed(world):
    me = signed_in(make_user())
    hidden, closed = open_store(world, "Hidden"), open_store(world, "Closed")
    Store.objects.filter(pk=hidden.pk).update(is_deleted=True)
    Store.objects.filter(pk=closed.pk).update(status=False)
    for store_id in (hidden.pk, closed.pk, 9999):
        body = call(me, "post", "store/follow", {"store_id": store_id}).json()
        assert body["status"] is False and body["message"] == "Store not found"
    assert StoreFollower.objects.count() == 0


def test_the_store_id_is_checked_and_messages_come_in_spanish(world):
    me = signed_in(make_user())
    assert call(me, "post", "store/follow", {}).json()["message"] == "The store id field is required."
    es = call(me, "post", "store/follow", {"language_code": "es"}).json()["message"]
    assert es == "El campo id de tienda es obligatorio."
    bad = call(me, "post", "store/follow", {"store_id": "abc"}).json()
    assert bad["status"] is False and bad["message"] == "The store id must be an integer."
    assert call(me, "post", "store/follow", {"store_id": "²"}).json()["status"] is False
    spanish = call(me, "post", "store/follow", {"store_id": 9999, "language_code": "es"}).json()["message"]
    assert spanish == "Tienda no encontrada"


def test_followed_stores_lists_own_stores_newest_first_in_the_shopper_language(world):
    me, other = make_user("me@example.com"), make_user("o@example.com")
    first, second, third = open_store(world, "First"), open_store(world, "Second"), open_store(world, "Third")
    StoreAddress.objects.create(store=second, language=world["es"], store_name="Segunda", store_logo="logo.png")
    for store in (first, second):
        call(signed_in(me), "post", "store/follow", {"store_id": store.pk})
    call(signed_in(other), "post", "store/follow", {"store_id": third.pk})
    Store.objects.filter(pk=first.pk).update(is_deleted=True)  # deleted after it was followed: not listed
    body = call(signed_in(me), "get", "user/followed-stores", {"language_code": "es"}).json()
    assert body["paginate"] == {"total_records": 1, "current_page_records": 1}
    row = body["data"][0]
    assert (row["store_id"], row["store_name"], row["store_logo"]) == (second.pk, "Segunda", "logo.png")
    assert row["followed_at"]


def test_followed_stores_are_paged_and_the_page_size_is_capped(world):
    me = make_user()
    stores = [open_store(world, f"S{i}") for i in range(3)]
    for store in stores:
        call(signed_in(me), "post", "store/follow", {"store_id": store.pk})
    page = call(signed_in(me), "get", "user/followed-stores", {"limit": 2, "page": 2}).json()
    assert page["paginate"] == {"total_records": 3, "current_page_records": 1}
    assert page["data"][0]["store_id"] == stores[0].pk
    huge = call(signed_in(me), "get", "user/followed-stores", {"limit": 100000, "page": "x"}).json()
    assert huge["status"] is True and len(huge["data"]) == 3


def test_a_shopper_follows_a_bounded_number_of_stores(world, monkeypatch):
    monkeypatch.setattr("apps.vendors.follow_services.MAX_FOLLOWED", 2)
    me = signed_in(make_user())
    stores = [open_store(world, f"S{i}") for i in range(3)]
    results = [call(me, "post", "store/follow", {"store_id": s.pk}).json()["status"] for s in stores]
    assert results == [True, True, False]
    assert MAX_FOLLOWED == 500
