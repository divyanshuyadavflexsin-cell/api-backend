from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest

from apps.common.legacy_import import converters as c
from apps.common.legacy_import.ordering import load_order

UTC = timezone.utc


def test_booleans_from_legacy_enums_and_tinyints():
    assert [c.to_bool(v) for v in ("1", "0", 1, 0, True, None, "")] == [
        True,
        False,
        True,
        False,
        True,
        None,
        None,
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1990-05-17", date(1990, 5, 17)),
        ("2026-01-02 10:00:00", date(2026, 1, 2)),
        ("", None),
        (None, None),
        ("0000-00-00", None),
        ("garbage", None),
    ],
)
def test_dates(raw, expected):
    assert c.parse_date(raw) == expected


def test_datetimes_are_utc_and_zero_dates_are_none():
    assert c.parse_datetime("2026-11-23 07:38:00") == datetime(2026, 11, 23, 7, 38, tzinfo=UTC)
    assert c.parse_datetime("2026-11-23") == datetime(2026, 11, 23, tzinfo=UTC)
    assert c.parse_datetime("0000-00-00 00:00:00") is None
    assert c.parse_datetime(datetime(2026, 1, 1, 5, 0)) == datetime(2026, 1, 1, 5, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("09:30", time(9, 30)), ("9:30", time(9, 30)), ("21:05:10", time(21, 5, 10)), ("9:30 AM", time(9, 30)),
        ("9:30 PM", time(21, 30)), ("12:00 AM", time(0, 0)), ("12:15 PM", time(12, 15)), (timedelta(hours=8, minutes=5), time(8, 5)),
        ("", None), ("25:00", None), ("closed", None), ('{"a":"error","trace":"..."}', None), (None, None),
    ],
)  # fmt: skip
def test_times_including_the_pasted_error_log(raw, expected):
    assert c.parse_time(raw) == expected


def test_delivery_fee_free_becomes_zero():
    assert c.parse_delivery_fee("free") == Decimal("0.00")
    assert c.parse_delivery_fee("Free") == Decimal("0.00")
    assert c.parse_delivery_fee("1.5") == Decimal("1.50")
    assert c.parse_delivery_fee(None) is None
    assert c.parse_delivery_fee("n/a") is None


def test_id_lists_from_comma_separated_text():
    assert c.parse_id_list("1,2, 3") == ([1, 2, 3], 0)
    assert c.parse_id_list("7") == ([7], 0)
    assert c.parse_id_list("1,1,2") == ([1, 2], 0)  # duplicates collapse
    assert c.parse_id_list("all, 4") == ([4], 1)
    assert c.parse_id_list(None) == ([], 0)
    assert c.parse_id_list("") == ([], 0)


def test_country_by_number_or_name():
    names = {"india": 1, "panama": 2}
    assert [c.parse_country(v, names) for v in ("1", "2", "India", "panama", "Mars", "", None)] == [
        1,
        2,
        1,
        2,
        None,
        None,
        None,
    ]


def test_nul_characters_are_removed():
    assert c.strip_nul("a\x00b") == "ab"


def test_load_order_puts_parents_first_and_survives_cycles():
    order = load_order(
        ["orders", "users", "order_items", "subscriptions"],
        [
            ("orders", "users"),
            ("order_items", "orders"),
            ("users", "subscriptions"),
            ("subscriptions", "users"),
        ],
    )
    assert order.index("orders") < order.index("order_items")
    assert set(order) == {"orders", "users", "order_items", "subscriptions"}
    assert load_order(["categories"], [("categories", "categories")]) == ["categories"]  # self reference
