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


class _Unreadable(ValueError):
    pass


def read_php_value(raw: str | bytes | None, *, default=None):
    """Any PHP-serialized array of numbers, strings, booleans and nested arrays (or JSON) as Python data.

    Reviews keep `image`, `video` and `feature_rating` like this. Laravel called `unserialize()` on the column, which
    builds OBJECTS from `O:` text: a column that holds hostile data becomes code execution. Objects are refused here
    (`default` is returned), as is anything malformed. A PHP array with keys 0..n-1 becomes a list, other arrays dicts.
    """
    if raw is None:
        return default
    data = raw if isinstance(raw, bytes) else str(raw).encode("utf-8", "surrogatepass")
    text = data.strip()
    if not text:
        return default
    if text[:1] in (b"[", b"{"):
        try:
            import json

            return json.loads(text)
        except (ValueError, RecursionError):
            return default
    try:
        value, end = _parse(text, 0, depth=0)
    except (_Unreadable, IndexError, ValueError, OverflowError, RecursionError):
        return default
    return value if end == len(text) else default


def _until(data: bytes, pos: int, stop: bytes) -> tuple[bytes, int]:
    end = data.index(stop, pos)
    return data[pos:end], end + 1


def _parse(data: bytes, pos: int, *, depth: int):
    if depth > 20:
        raise _Unreadable("too deep")
    kind = data[pos : pos + 1]
    if kind == b"N":
        if data[pos : pos + 2] != b"N;":
            raise _Unreadable("bad null")
        return None, pos + 2
    if data[pos + 1 : pos + 2] != b":":
        raise _Unreadable("bad type")
    pos += 2
    if kind == b"i":
        number, pos = _until(data, pos, b";")
        return int(number), pos
    if kind == b"d":
        number, pos = _until(data, pos, b";")
        return float(number), pos
    if kind == b"b":
        flag, pos = _until(data, pos, b";")
        return flag == b"1", pos
    if kind == b"s":
        size, pos = _until(data, pos, b":")
        length = int(size)
        if length < 0 or data[pos : pos + 1] != b'"' or data[pos + 1 + length : pos + 3 + length] != b'";':
            raise _Unreadable("bad string")
        return data[pos + 1 : pos + 1 + length].decode("utf-8", "replace"), pos + 3 + length
    if kind == b"a":
        size, pos = _until(data, pos, b":")
        count = int(size)
        if count < 0 or count > 10_000 or data[pos : pos + 1] != b"{":
            raise _Unreadable("bad array")
        pos += 1
        items = []
        for _ in range(count):
            key, pos = _parse(data, pos, depth=depth + 1)
            item, pos = _parse(data, pos, depth=depth + 1)
            items.append((key, item))
        if data[pos : pos + 1] != b"}":
            raise _Unreadable("bad array end")
        keys = [k for k, _ in items]
        if keys == list(range(len(items))):
            return [v for _, v in items], pos + 1
        return {str(k): v for k, v in items}, pos + 1
    raise _Unreadable("objects and unknown types are refused")
