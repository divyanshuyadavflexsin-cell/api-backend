import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.catalog.models import Product, ProductDescription
from apps.locations.models import Country, Language
from apps.vendors.models import Store, StoreAddress

GUEST_A = "3f2c8a9e-1b7d-4c55-9a10-0123456789ab"
GUEST_B = "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def world(db):
    return {
        "india": Country.objects.create(id=1, name="India"),
        "panama": Country.objects.create(id=2, name="Panama"),
        "en": Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1),
        "es": Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2),
    }


@pytest.fixture
def seller(world):
    return User.objects.create(
        email="seller@example.com", user_type="supplier", status=1, first_name="Sam", country_id=1
    )


@pytest.fixture
def shop(world):
    return open_store(world)


def open_store(world, name="Shop"):
    store = Store.objects.create(created_by=1, country=world["india"], status=True)
    StoreAddress.objects.create(
        store=store, language=world["en"], store_name=name, latitude="28.9", longitude="77.7", country=world["india"]
    )
    return store


def make_product(world, seller, store, name="Blue Shirt", price="100", **fields):
    values = {
        "price": price,
        "special_price": float(price),
        "quantity": 5,
        "total_quantity": 50,
        "status": True,
        **fields,
    }
    p = Product.objects.create(store=store, country=world["india"], created_by=seller.pk, **values)
    for lang in ("en", "es"):
        ProductDescription.objects.create(
            product=p,
            language=world[lang],
            product_name=name if lang == "en" else f"{name} (es)",
            slug=name.lower().replace(" ", "-") + ("" if lang == "en" else "-es"),
            description="<p>An item</p>",
            featured_image_name="a.png",
            featured_dir_name="store_documents",
        )
    return p


def make_user(email="me@example.com", **fields):
    return User.objects.create(email=email, user_type="user", status=1, country_id=1, **fields)


def signed_in(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)[0]}")
    return client


def call(client, method, url, data=None, **extra):
    send = getattr(client, method)
    if method in ("get", "delete"):
        return send(f"/api/v1/{url}", data or {}, **extra)
    return send(f"/api/v1/{url}", data or {}, format="json", **extra)
