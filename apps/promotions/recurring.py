"""Reading the recurrence of a recurring promo. It is a text of recurrence ids ("1,3,4"); the oldest rows hold an
interval such as "2 weeks" instead, which are the first nine recurrences."""

import json

LEGACY_INTERVALS = {
    "1 day": 1,
    "1 week": 2,
    "2 weeks": 3,
    "1 month": 4,
    "2 months": 5,
    "3 months": 6,
    "4 months": 7,
    "6 months": 8,
    "1 year": 9,
}


def ids_in(raw) -> list[int]:
    """The recurrence ids in what is stored (or sent): "1,3", [1, "3"], "[1,3]" or an old interval text."""
    if raw is None or raw == "":
        return []
    if isinstance(raw, int) and not isinstance(raw, bool):
        return [raw]
    if isinstance(raw, str):
        text = raw.strip()
        if text.lower() in LEGACY_INTERVALS:
            return [LEGACY_INTERVALS[text.lower()]]
        if text.startswith("["):
            try:
                raw = json.loads(text)
            except ValueError:
                return []
        else:
            raw = text.split(",")
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for item in raw:
        text = str(item).strip()
        if text.lstrip("-").isdigit() and int(text) > 0 and int(text) not in out:
            out.append(int(text))
    return out
