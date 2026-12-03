import pytest
from django.core.cache import cache

from apps.locations.models import Country, Language
from apps.shopping.tests.conftest import seller, shop  # noqa: F401  (fixtures shared with the shopping tests)


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def world(db):
    """Two countries (1 India, 2 Panama) and the two languages every name is stored in."""
    return {
        "india": Country.objects.create(id=1, name="India"),
        "panama": Country.objects.create(id=2, name="Panama"),
        "en": Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1),
        "es": Language.objects.create(id=2, language_name="Spanish", language_code="es", sort_order=2),
    }
