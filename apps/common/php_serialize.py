"""Reads and writes the PHP-serialized shapes the legacy data holds: a list of strings (`category.features`) and the
attribute choices of an order item (`order_items.order_storage`).

PHP stored `a:2:{i:0;s:3:"abc";i:1;s:2:"de";}`. New rows are written as JSON; both are read.
"""

import json
import re

_ITEM = re.compile(rb'i:\d+;s:(\d+):"')


def read_string_list(raw: str | None) -> list[str]:
    """A list of strings from PHP-serialized text or JSON. Anything unreadable gives an empty list."""
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            return [str(item) for item in json.loads(text)]
        except ValueError:
            return []
    if not text.startswith("a:") or "{" not in text:
        return []
    # PHP counts BYTES in s:N, so the text is walked as bytes. The next item is searched after the previous value,
    # so a value that itself contains `i:0;s:1:"` cannot be mistaken for an item.
    data, out, pos = text.encode(), [], text.index("{") + 1
    while match := _ITEM.match(data, pos):
        start, length = match.end(), int(match.group(1))
        out.append(data[start : start + length].decode(errors="replace"))
        pos = start + length + 2  # closing quote and semicolon
    return out


def write_string_list(items: list[str]) -> str:
    return json.dumps([str(i) for i in items], ensure_ascii=False)


_PAIR = re.compile(r'i:\d+;a:2:\{s:\d+:"attr_id";i:(\d+);s:\d+:"attribute_value_id";i:(\d+);\}')


def read_attribute_choices(raw: str | None) -> list[tuple[int, int]]:
    """The (attribute id, value id) pairs an order item was bought with, from `order_items.order_storage`
    (PHP-serialized, or JSON for rows written here). Anything unreadable gives an empty list."""
    text = (raw or "").strip()
    if text.startswith("["):
        try:
            return [(int(i["attr_id"]), int(i["attribute_value_id"])) for i in json.loads(text)]
        except (ValueError, KeyError, TypeError):
            return []
    return [(int(a), int(v)) for a, v in _PAIR.findall(text)]


def write_attribute_choices(pairs: list[tuple[int, int]]) -> str:
    return json.dumps([{"attr_id": a, "attribute_value_id": v} for a, v in pairs])
