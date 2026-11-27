from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import User
from apps.locations.models import Country

pytestmark = pytest.mark.django_db


def run(*passwords, **options):
    out = StringIO()
    with patch("apps.authn.management.commands.create_admin.getpass", side_effect=list(passwords)):
        call_command("create_admin", stdout=out, **options)
    return out.getvalue()


@pytest.fixture
def panama(db):
    return Country.objects.create(id=2, name="Panama", code="PA")


def test_it_creates_an_admin_with_a_typed_password(panama):
    run("a-long-password-1", "a-long-password-1", email="Boss@Example.com", first_name="Boss")
    user = User.objects.get(email="boss@example.com")
    assert (user.user_type, user.status, user.country_id, user.is_deleted) == ("admin", 1, 2, False)
    assert user.check_password("a-long-password-1")


def test_it_refuses_a_second_password_that_differs_or_a_short_one(panama):
    with pytest.raises(CommandError, match="not the same"):
        run("a-long-password-1", "a-long-password-2", email="a@example.com", first_name="A")
    with pytest.raises(CommandError, match="at least"):
        run("short", "short", email="a@example.com", first_name="A")
    assert not User.objects.filter(email="a@example.com").exists()


def test_it_never_changes_an_existing_user(panama):
    User.objects.create(email="old@example.com", user_type="supplier", status=1, country_id=2)
    with pytest.raises(CommandError, match="already exists"):
        run("a-long-password-1", "a-long-password-1", email="OLD@example.com", first_name="X")
    assert User.objects.get(email="old@example.com").user_type == "supplier"


def test_it_asks_for_the_reference_data_when_the_country_is_missing(db):
    with pytest.raises(CommandError, match="loaddata"):
        run("a-long-password-1", "a-long-password-1", email="n@example.com", first_name="N")
