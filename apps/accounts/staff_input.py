"""What the staff form sends (Laravel `StaffController@Create`, `AddStaffMemberinDraft`, `update`)."""

from .person_input import PersonInputError, parse_person_input

StaffInputError = PersonInputError


def _ids(raw) -> list[int]:
    if raw in (None, ""):
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(str(i).strip().isdigit() for i in raw):
        raise StaffInputError("The store field must be a list of ids.")
    return list(dict.fromkeys(int(str(i).strip()) for i in raw))


def parse_staff_input(data: dict, *, draft: bool) -> dict:
    return {**parse_person_input(data, draft=draft), "store_ids": _ids(data.get("store_id"))}
