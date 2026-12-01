"""The whole import, run on a small invented legacy database (no real data)."""

from datetime import time

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model

from apps.common.legacy_import.runner import Importer
from apps.common.legacy_import.spec import load_spec

pytestmark = pytest.mark.django_db
SPEC = load_spec()
DUMMY = {"varchar": "", "char": "", "text": "", "longtext": "", "int": 0, "bigint": 0, "smallint": 0, "tinyint": 0,
         "double": 0, "float": 0, "decimal": 0, "datetime": "2020-01-01 00:00:00", "timestamp": "2020-01-01 00:00:00",
         "date": "2020-01-01", "time": "00:00:00", "json": None}  # fmt: skip


def row(table: str, **given) -> dict:
    """A full legacy row: the given values, NULL for nullable columns, a neutral value for the others."""
    out = {}
    for col in SPEC.schema[table]["columns"]:
        name = col["name"]
        if name in given:
            out[name] = given[name]
        elif col["nullable"]:
            out[name] = None
        elif (table, name) in SPEC.relations and col["type"] in ("int", "bigint", "smallint", "tinyint"):
            out[name] = 1  # a required reference: point at row 1 (the invented data has one for the common tables)
        elif col["type"] == "enum":
            out[name] = col["enum"][0]
        else:
            out[name] = DUMMY[col["type"]]
    return out


class FakeSource:
    def __init__(self, data: dict[str, list[dict]]) -> None:
        self.data = data

    def rows(self, table: str):
        return iter(self.data.get(table, []))


def legacy() -> dict[str, list[dict]]:
    user = lambda i, **kw: row("users", id=i, email=f"u{i}@example.com", user_type="supplier", **kw)  # noqa: E731
    return {
        "countries": [row("countries", id=1, name="India"), row("countries", id=2, name="Panama")],
        "languages": [row("languages", id=1, name="English")],
        "users": [
            user(1, country_id="1", on_trial="1", is_account_activate="0", status=2),
            user(2, country_id="India", active_subscription=5),  # the name instead of the id; plan 5 (loaded later)
            user(3, country_id="panama"),
            user(4, country_id="Mars"),  # unknown country
        ],
        "subscriptions": [row("subscriptions", id=5, user_id=2)],
        "stores": [
            row("stores", id=10, user_id=2, staff_id="3"),
            row("stores", id=11, user_id=2, staff_id="word"),
        ],
        "staff_members": [row("staff_members", id=100, user_id=3, store_id="10,11")],
        "store_timing": [
            row("store_timing", id=1, store_id=10, opening_time="9:30 AM", closing_time="21:00"),
            row("store_timing", id=2, store_id=999, opening_time="08:00", closing_time="17:00"),  # deleted store
            row("store_timing", id=3, store_id=11, opening_time="garbage", closing_time="17:00"),
        ],
        "categories": [
            row("categories", id=1, parent_id=0, attribute_id="1,2"),  # 0 = a top category
            row("categories", id=2, parent_id=1, attribute_id="99"),  # attribute 99 does not exist
        ],
        "attributes": [row("attributes", id=1), row("attributes", id=2)],
        "states": [row("states", id=1, name="S", country_id=1)],
        "regions": [row("regions", id=1, name="R", country_id=1, state_id=1, created_at="0000-00-00 00:00:00")],
    }


@pytest.fixture
def imported():
    importer = Importer(FakeSource(legacy()), SPEC)
    return importer.run()


def test_import_passes_its_own_verification(imported):
    assert imported.problems == []
    assert imported.ok, [m for t in imported.tables.values() for m in t.mismatches]


def test_country_by_id_by_name_and_unknown(imported):
    users = get_user_model().objects
    assert [users.get(pk=i).country_id for i in (1, 2, 3, 4)] == [1, 1, 2, None]
    assert imported.tables["users"].unparsed["country_id: not a usable id, set to NULL"] == 1


def test_a_legacy_supplier_is_imported_as_a_vendor(imported):
    users = get_user_model().objects
    assert (
        list(users.order_by("pk").values_list("user_type", flat=True)) == ["vendor"] * 4
    )  # the legacy rows said "supplier"
    assert not users.filter(user_type="supplier").exists()


def test_legacy_enums_became_booleans_and_codes(imported):
    user = get_user_model().objects.get(pk=1)
    assert user.on_trial is True
    assert user.is_account_activate is False
    assert user.status == 2


def test_rows_of_a_deleted_parent_are_dropped_and_bad_times_become_null(imported):
    timing = apps.get_model("vendors", "StoreTiming").objects
    assert sorted(timing.values_list("pk", flat=True)) == [1, 3]
    assert timing.get(pk=1).opening_time == time(9, 30)
    assert timing.get(pk=1).closing_time == time(21, 0)
    assert timing.get(pk=3).opening_time is None
    assert imported.tables["store_timing"].dropped_ids == [2]
    assert imported.tables["store_timing"].unparsed["opening_time: unreadable, set to NULL"] == 1


def test_zero_in_a_reference_means_none_and_zero_dates_are_null(imported):
    category = apps.get_model("catalog", "Category").objects
    assert category.get(pk=1).parent_id is None
    assert category.get(pk=2).parent_id == 1
    assert apps.get_model("locations", "Region").objects.get(pk=1).created_at is None


def test_two_tables_pointing_at_each_other_load(imported):
    assert get_user_model().objects.get(pk=2).active_subscription_id == 5


def test_staff_and_store_lists_merge_into_one_relationship_table(imported):
    pairs = set(apps.get_model("vendors", "StoreStaff").objects.values_list("store_id", "user_id"))
    assert pairs == {(10, 3), (11, 3)}  # store side gave (10, 3); staff side gave (10, 3) and (11, 3)
    stats = imported.links["store_staff"]
    assert stats["in both"] == 1
    assert stats["only on the staff side"] == 1
    assert stats["loaded (the union of both)"] == 2


def test_category_attribute_list_keeps_only_existing_attributes(imported):
    link = apps.get_model("catalog", "CategoryAttribute").objects
    assert set(link.values_list("category_id", "attribute_id")) == {(1, 1), (1, 2)}
    assert imported.links["category_attributes"]["ids not usable (words, unknown or dropped ids)"] == 1


def test_new_rows_get_ids_after_the_imported_ones(imported):
    user = get_user_model().objects.create_user("new@example.com", "Abcdef1!", user_type="user")
    assert user.pk == 5  # the sequence continues after the highest imported id (4)


def test_a_required_column_without_a_value_stops_the_import_with_a_clear_message():
    data = legacy()
    data["regions"] = [row("regions", id=1, name="R", country_id=0, state_id=1)]  # a region needs a country
    report = Importer(FakeSource(data), SPEC).run()
    assert not report.ok
    assert any("regions.country_id" in p and "required column" in p for p in report.problems)
