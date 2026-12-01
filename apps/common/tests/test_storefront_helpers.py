"""Phase 0 of the storefront migration: the shared input readers, the safe PHP reader and nearby stores."""

import pytest
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from apps.accounts.models import User
from apps.authn.authentication import OptionalBearerTokenAuthentication
from apps.authn.tokens import issue_token
from apps.common import storefront as sf
from apps.common.php_serialize import read_php_value
from apps.vendors.models import Store, StoreAddress
from apps.vendors.storefront_selectors import haversine_km, nearby_stores


@pytest.fixture
def world(db):
    from apps.locations.models import Country, Language

    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)
    return {"india": Country.objects.create(id=1, name="India"), "panama": Country.objects.create(id=2, name="Panama"),
            "en": Language.objects.get(pk=1)}  # fmt: skip


def drf(path="/x", **headers):
    return Request(APIRequestFactory().get(path, **headers))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("12", 12), (" 7 ", 7), (3, 3), ("²", None), ("١٢", None), ("1e3", None), ("-1", None), ("", None), (None, None),
     (True, None), ("1" * 12, None), (2_147_483_648, None), ("1.5", None), ([1], None)],
)  # fmt: skip
def test_ascii_int_only_accepts_plain_digits(raw, expected):
    assert sf.ascii_int(raw) == expected


@pytest.mark.parametrize(
    ("raw", "limit", "expected"),
    [("28.9", 90, 28.9), (" -77.7 ", 180, -77.7), ("91", 90, None), ("nan", 90, None), ("inf", 90, None),
     ("1);DROP", 90, None), (None, 90, None), ("", 90, None), ([1], 90, None), ("1e2", 180, 100.0)],
)  # fmt: skip
def test_coordinates_are_numbers_in_range_or_ignored(raw, limit, expected):
    assert sf.coordinate(raw, limit=limit) == expected


def test_int_list_accepts_every_shape_the_store_filter_arrives_in():
    assert sf.int_list("[1,2, 3]") == [1, 2, 3]
    assert sf.int_list('["4","5"]') == [4, 5]
    assert sf.int_list([6, "7", "x", 6]) == [6, 7]
    assert sf.int_list("1,2,3,4", limit=2) == [1, 2]
    assert sf.int_list("") == [] and sf.int_list(None) == [] and sf.int_list("a,b") == []


def test_money_follows_php_number_format():
    assert [sf.money(v) for v in ("1", 2.005, "3.456", None, "abc", "1e400", float("nan"), 0)] == [
        "1.00", "2.01", "3.46", "0.00", "0.00", "0.00", "0.00", "0.00",
    ]  # fmt: skip


def test_page_params_are_clamped():
    request = drf("/x?page=0&per_page=100000")
    assert sf.page_params(request) == (1, 100, 0)
    assert sf.page_params(drf("/x?page=3&per_page=20")) == (3, 20, 40)
    assert sf.page_params(drf("/x?page=zz&per_page=-5")) == (1, 10, 0)


def test_direction_defaults_to_desc():
    assert [sf.direction(v) for v in ("asc", "ASC", "DESC", "up", None, "")] == [
        "ASC",
        "ASC",
        "DESC",
        "DESC",
        "DESC",
        "DESC",
    ]


def test_country_comes_from_the_header_and_never_raises():
    assert sf.country_id(drf("/x", HTTP_COUNTRY_ID="2")) == 2
    assert sf.country_id(drf("/x", HTTP_COUNTRY_ID="²")) == 1
    assert sf.country_id(drf("/x", HTTP_COUNTRY_ID="-3")) == 1
    assert sf.country_id(drf("/x?country_id=5"), allow_body=True) == 5
    assert sf.country_id(drf("/x?country_id=5")) == 1  # the header only, unless the endpoint allows the body


# ---------------------------------------------------------------- the safe PHP reader
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('a:2:{i:0;s:3:"abc";i:1;s:2:"de";}', ["abc", "de"]),
        ('a:1:{i:0;a:2:{s:4:"name";s:5:"Valor";s:6:"rating";i:5;}}', [{"name": "Valor", "rating": 5}]),
        ('a:2:{s:1:"a";d:1.5;s:1:"b";b:1;}', {"a": 1.5, "b": True}),
        ('a:1:{i:0;N;}', [None]),
        ('["x", 1]', ["x", 1]),
        ('s:6:"héllo";', "héllo")  # PHP counts bytes: é is two,
    ],
)  # fmt: skip
def test_php_reader_reads_arrays(raw, expected):
    assert read_php_value(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ['O:8:"stdClass":1:{s:1:"a";i:1;}', 'C:3:"Foo":0:{}', 'a:1:{i:0;s:99:"x";}', 'a:2:{i:0;i:1;}', "a:99999:{}",
     "garbage", "", "a:1:{i:0;i:1;}trailing", '{"broken', "i:abc;", "a:1:{" * 30],
)  # fmt: skip
def test_php_reader_refuses_objects_and_malformed_data(raw):
    """Laravel called unserialize(): an `O:` value in a column builds an object (code execution). Here: default."""
    assert read_php_value(raw, default="DEFAULT") == "DEFAULT"


# ---------------------------------------------------------------- optional authentication
@pytest.mark.django_db
def test_optional_authentication_never_raises_but_still_identifies(world):
    user = User.objects.create(email="a@x.io", user_type="user", status=1, country_id=1)
    auth = OptionalBearerTokenAuthentication()
    good = drf("/x", HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    assert auth.authenticate(good)[0] == user
    for header in ("Bearer nonsense", "Bearer", "Bearer a b", "Token xyz", ""):
        assert auth.authenticate(drf("/x", HTTP_AUTHORIZATION=header)) is None
    User.objects.filter(pk=user.pk).update(is_deleted=True)
    assert auth.authenticate(good) is None  # a deleted account is a guest, not a 500


@pytest.mark.django_db
def test_private_endpoints_still_refuse_a_bad_token(world):
    client = APIClient()
    assert client.get("/api/v1/logout", HTTP_AUTHORIZATION="Bearer nonsense").status_code == 401
    assert client.get("/api/v1/logout").status_code == 401


# ---------------------------------------------------------------- nearby stores
def make_store(world, name, lat, lng, country="india", **kw):
    store = Store.objects.create(created_by=1, country=world[country], **kw)
    StoreAddress.objects.create(
        store=store, language=world["en"], store_name=name, latitude=lat, longitude=lng, country=world[country]
    )
    return store


def test_haversine_is_close_to_known_distances():
    assert haversine_km(28.6139, 77.2090, 19.0760, 72.8777) == pytest.approx(1153, rel=0.01)  # Delhi - Mumbai
    assert haversine_km(10, 10, 10, 10) == 0


@pytest.mark.django_db
def test_nearby_stores_sort_by_distance_and_keep_stores_with_bad_coordinates(world, settings):
    far = make_store(world, "Far", "19.07", "72.87")
    near = make_store(world, "Near", "28.7", "77.1")
    broken = make_store(world, "Broken", "not-a-number", "")
    make_store(world, "Closed", "28.6", "77.2", status=False)
    make_store(world, "Gone", "28.6", "77.2", is_deleted=True)
    make_store(world, "Abroad", "28.6", "77.2", country="panama")

    found = nearby_stores(country_id=1, language_id=1, lat=28.6, lng=77.2)
    assert [s.id for s in found] == [near.pk, far.pk, broken.pk]  # unknown distance goes last, but stays offered
    assert found[0].distance < 20 and found[2].distance is None

    settings.STOREFRONT_RADIUS_KM = 100
    assert [s.id for s in nearby_stores(country_id=1, language_id=1, lat=28.6, lng=77.2)] == [near.pk, broken.pk]
    settings.STOREFRONT_RADIUS_KM = 5
    assert [s.id for s in nearby_stores(country_id=1, language_id=1, lat=28.6, lng=77.2)] == [
        near.pk,
        broken.pk,
    ]  # the 3x tier (15 km) reaches it
    without = nearby_stores(country_id=1, language_id=1, lat=None, lng=None)
    assert {s.id for s in without} == {far.pk, near.pk, broken.pk}
