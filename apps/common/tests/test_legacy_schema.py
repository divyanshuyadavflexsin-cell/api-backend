"""Guards the generated models against the legacy database definition (tools/legacy_schema)."""

import json
import sys
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
from django.db import models

TOOLS = Path(settings.BASE_DIR) / "tools" / "legacy_schema"
sys.path.insert(0, str(TOOLS))
import registry as R  # noqa: E402
from relations import RELATIONS  # noqa: E402

LEGACY = json.loads((TOOLS / "legacy_schema.json").read_text())["tables"]
MODELS = {m._meta.db_table: m for m in apps.get_models() if m._meta.app_label in set(R.APP_OF.values())}


def test_every_legacy_table_is_either_ported_or_dropped_with_a_reason():
    ported, dropped, legacy = set(R.APP_OF), set(R.DROPPED), set(LEGACY)
    assert ported | dropped == legacy
    assert not ported & dropped
    assert all(R.DROPPED.values())


def test_ported_tables_have_a_model_and_dropped_tables_do_not():
    assert set(R.APP_OF) <= set(MODELS)
    assert not set(R.DROPPED) & set(MODELS)
    assert {"store_staff", "category_attributes"} <= set(MODELS)  # the two relationship tables


def test_no_legacy_column_is_silently_lost():
    lost = {}
    for table in R.APP_OF:
        model_columns = {f.column for f in MODELS[table]._meta.concrete_fields}
        missing = {
            c["name"] for c in LEGACY[table]["columns"] if (table, c["name"]) not in R.OMIT_COLUMNS
        } - model_columns
        if missing:
            lost[table] = sorted(missing)
    assert not lost


def test_every_detected_relationship_is_a_real_foreign_key_to_the_right_table():
    wrong = []
    for (table, column), (target, _policy, _zero) in RELATIONS.items():
        field = next(f for f in MODELS[table]._meta.concrete_fields if f.column == column)
        if not isinstance(field, models.ForeignKey) or field.related_model._meta.db_table != target:
            wrong.append((table, column, target))
    assert not wrong


def test_foreign_keys_of_the_legacy_database_were_kept():
    for table, info in LEGACY.items():
        if table not in R.APP_OF:
            continue
        for fk in info["fks"]:
            if fk["to"] in R.APP_OF:
                assert (table, fk["column"]) in RELATIONS


@pytest.mark.parametrize(
    ("table", "column", "field_type"),
    [
        ("users", "on_trial", models.BooleanField),  # was enum('1','0')
        ("users", "is_account_activate", models.BooleanField),
        ("users", "status", models.SmallIntegerField),  # a code 0 to 3, not a boolean
        ("users", "country_id", models.ForeignKey),  # was text ("1", "India", "panama")
        ("orders", "delivery_fee", models.DecimalField),  # was text ("free", "1.50")
        ("orders", "total_amount", models.DecimalField),  # was double
        ("account_holder_information", "dob", models.DateField),  # was text
        ("store_timing", "opening_time", models.TimeField),  # was text (once an error log)
        ("announcements", "expire_at", models.DateTimeField),
        ("user_settings", "order_placed", models.BooleanField),
    ],
)
def test_cleaned_column_types(table, column, field_type):
    field = next(f for f in MODELS[table]._meta.concrete_fields if f.column == column)
    assert isinstance(field, field_type)


def test_the_comma_separated_id_lists_became_relationship_tables():
    assert ("staff_members", "store_id") in R.OMIT_COLUMNS
    assert "store_id" not in {f.column for f in MODELS["staff_members"]._meta.concrete_fields}
    assert {f.column for f in MODELS["store_staff"]._meta.concrete_fields} >= {"store_id", "user_id"}


@pytest.mark.django_db
def test_user_model_is_the_legacy_users_table_and_hashes_passwords():
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    assert user_model._meta.db_table == "users"
    assert user_model.USERNAME_FIELD == "email"
    user = user_model.objects.create_user("a@example.com", "Abcdef1!", first_name="A", user_type="supplier")
    assert user.check_password("Abcdef1!")
    assert user.password != "Abcdef1!"
    assert user_model.objects.get(email="a@example.com").user_type == "supplier"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "model", sorted(MODELS.values(), key=lambda m: m._meta.db_table), ids=lambda m: m._meta.db_table
)
def test_every_model_matches_its_postgresql_table(model):
    """A real SELECT with every column: fails if the model and the database disagree on any column."""
    assert model.objects.count() == 0
    assert list(model.objects.all()[:1]) == []
