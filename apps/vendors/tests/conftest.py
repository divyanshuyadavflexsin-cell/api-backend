import pytest
from django.core.cache import cache

from apps.shopping.tests.conftest import world  # noqa: F401  (countries and languages shared with the shopping tests)


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
