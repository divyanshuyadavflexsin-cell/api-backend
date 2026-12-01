"""Migration accounts.0003: `users.user_type` 'supplier' becomes 'vendor' (and back)."""

import importlib

import pytest
from django.apps import apps

from apps.accounts.models import User

pytestmark = pytest.mark.django_db
migration = importlib.import_module("apps.accounts.migrations.0003_user_type_vendor")


def make(email, user_type):
    return User.objects.create(email=email, user_type=user_type, status=1)


def types():
    return dict(User.objects.values_list("email", "user_type"))


def test_every_supplier_becomes_a_vendor_and_nobody_else_changes():
    for email, kind in (("a@x.com", "supplier"), ("b@x.com", "supplier"), ("c@x.com", "admin"), ("d@x.com", "user"),
                        ("e@x.com", "staff"), ("f@x.com", "sub_admin"), ("g@x.com", "vendor")):  # fmt: skip
        make(email, kind)
    migration.suppliers_become_vendors(apps, None)
    assert types() == {"a@x.com": "vendor", "b@x.com": "vendor", "c@x.com": "admin", "d@x.com": "user",
                       "e@x.com": "staff", "f@x.com": "sub_admin", "g@x.com": "vendor"}  # fmt: skip


def test_it_can_be_undone():
    make("a@x.com", "vendor")
    make("b@x.com", "admin")
    migration.vendors_become_suppliers(apps, None)
    assert types() == {"a@x.com": "supplier", "b@x.com": "admin"}


def test_it_is_harmless_on_an_empty_database_and_when_run_twice():
    migration.suppliers_become_vendors(apps, None)
    make("a@x.com", "supplier")
    migration.suppliers_become_vendors(apps, None)
    migration.suppliers_become_vendors(apps, None)
    assert types() == {"a@x.com": "vendor"}


def test_the_model_allows_vendor_and_no_longer_supplier():
    allowed = [value for value, _ in User._meta.get_field("user_type").choices]
    assert allowed == ["user", "vendor", "admin", "sub_admin", "staff"]
