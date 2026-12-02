import json

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffMember, User
from apps.accounts.role_catalog import OTHER_MODULES
from apps.authn.tokens import issue_token
from apps.chat.models import ChatConversation, ChatMessage
from apps.locations.models import Country, Language

pytestmark = pytest.mark.django_db
BASE = "/api/v1/chat"


@pytest.fixture(autouse=True)
def world(db):
    from django.core.cache import cache

    cache.clear()  # the send limit counts in the cache, which the tests share
    Country.objects.create(id=1, name="India")
    Country.objects.create(id=2, name="Panama")
    Language.objects.create(id=1, language_name="English", language_code="en", sort_order=1)


def role(chat: bool) -> int:
    perms = [
        {
            "name": n,
            "is_checked": n == "Chat" and chat,
            "permission": [{"name": a, "is_checked": n == "Chat" and chat} for a in acts],
        }
        for n, acts in OTHER_MODULES.items()
    ]
    return Role.objects.create(name="r", guard_name="1", country_id=1, permission=json.dumps(perms)).pk


def make(kind, email, first="Pat", country=1, chat=True, status=1):
    return User.objects.create(
        email=email,
        user_type=kind,
        status=status,
        first_name=first,
        last_name="Z",
        country_id=country,
        role=role(chat) if kind in ("staff", "sub_admin") else None,
    )


def staff_of(vendor, email, first="Sam", chat=True):
    person = make("staff", email, first, chat=chat)
    StaffMember.objects.create(
        user=person, language_id=1, first_name=first, last_name="Q", status=True, created_by=vendor.pk, country_id=1
    )
    return person


def api(who, country=None):
    client = APIClient()
    extra = {"HTTP_COUNTRY_ID": str(country)} if country else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(who)[0]}", **extra)
    return client


def write(client, to, text="Hello", subject="Help"):
    return client.post(
        f"{BASE}/conversations/start", {"user_id": to.pk, "subject": subject, "message": text}, format="json"
    )


@pytest.fixture
def team():
    admin, vendor = make("admin", "admin@example.com", "Ada"), make("vendor", "v1@example.com", "Vic")
    return {
        "admin": admin,
        "sub": make("sub_admin", "sub@example.com", "Sue"),
        "vendor": vendor,
        "staff": staff_of(vendor, "s1@example.com"),
        "rival": make("vendor", "v2@example.com", "Rex"),
        "rival_staff": staff_of(make("vendor", "v3@example.com", "Rob"), "s2@example.com", "Rae"),
    }


def ids(client, **params):
    return sorted(c["id"] for c in client.get(f"{BASE}/contacts", params).json()["records"])


# ------------------------------------------------------------------------------------------------ who can talk to whom
def test_each_kind_of_user_sees_only_the_people_they_may_write_to(team):
    t = team
    assert ids(api(t["vendor"])) == sorted([t["admin"].pk, t["staff"].pk])  # admins and their own staff, no sub admin
    assert ids(api(t["staff"])) == sorted([t["admin"].pk, t["vendor"].pk])  # their vendor and the admins
    everyone = {
        t["vendor"].pk,
        t["rival"].pk,
        t["staff"].pk,
        t["rival_staff"].pk,
        User.objects.get(email="v3@example.com").pk,
    }
    assert set(ids(api(t["admin"]))) == everyone  # vendors and staff of the country
    assert set(ids(api(t["sub"]))) == everyone
    assert ids(api(t["admin"], country=2)) == []  # the selected country decides


def test_a_search_finds_a_person_by_any_words_of_the_name_or_the_email(team):
    def names(word):
        found = api(team["admin"]).get(f"{BASE}/contacts", {"keyword": word}).json()["records"]
        return [c["name"] for c in found]

    assert names("vic z") == ["Vic Z"] and names("v2@example") == ["Rex Z"] and names("nobody") == []


# ----------------------------------------------------------------------------------------------------------- a chat
def test_a_vendor_and_an_admin_write_to_each_other_and_the_unread_counts_follow(team):
    vendor, admin = api(team["vendor"]), api(team["admin"])
    first = write(vendor, team["admin"], "Need help with my store").json()
    assert first["status"] is True and first["record"]["is_me"] is True and first["record"]["subject"] == "Help"
    conv = first["conversation_id"]
    saved = ChatConversation.objects.get(pk=conv)
    assert (saved.vendor_id, saved.admin_id, saved.staff_id) == (team["vendor"].pk, team["admin"].pk, None)

    assert admin.get(f"{BASE}/unread-count").json()["unread_count"] == 1
    assert vendor.get(f"{BASE}/unread-count").json()["unread_count"] == 0
    row = next(c for c in admin.get(f"{BASE}/contacts").json()["records"] if c["id"] == team["vendor"].pk)
    assert row["unread_count"] == 1 and row["conversation_id"] == conv and row["last_message_at"]
    assert admin.get(f"{BASE}/contacts").json()["records"][0]["id"] == team["vendor"].pk  # unread chats come first

    assert admin.post(f"{BASE}/conversations/{conv}/seen").json()["unread_count"] == 0
    assert admin.get(f"{BASE}/unread-count").json()["unread_count"] == 0
    assert ChatMessage.objects.get(conversation=conv).read_at is not None

    reply = admin.post(f"{BASE}/conversations/{conv}/messages", {"message": "Of course"}, format="json").json()
    assert reply["record"]["sender_name"] == "Ada Z" and reply["record"]["subject"] == "Help"  # the subject carries on
    assert vendor.get(f"{BASE}/unread-count").json()["unread_count"] == 1
    got = vendor.get(f"{BASE}/conversations/{conv}/messages").json()
    assert [m["body"] for m in got["records"]] == ["Need help with my store", "Of course"]
    assert got["conversation"]["can_write"] is True and got["has_more"] is False


def test_writing_to_the_same_person_again_continues_the_same_conversation(team):
    vendor = api(team["vendor"])
    one = write(vendor, team["admin"], "one").json()["conversation_id"]
    two = write(vendor, team["admin"], "two", subject="New subject").json()["conversation_id"]
    assert one == two and ChatConversation.objects.count() == 1
    assert ChatConversation.objects.get(pk=one).subject == "New subject"
    # the old field names still name the other person
    old = api(team["admin"]).post(
        f"{BASE}/conversations/start", {"vendor_id": team["vendor"].pk, "message": "hi"}, format="json"
    )
    assert old.json()["conversation_id"] == one


def test_a_vendor_chats_with_their_own_staff_and_a_staff_member_with_their_vendor_and_the_admin(team):
    t = team
    direct = write(api(t["vendor"]), t["staff"], "Open the shop").json()["conversation_id"]
    assert (ChatConversation.objects.get(pk=direct).admin_id, ChatConversation.objects.get(pk=direct).staff_id) == (
        None,
        t["staff"].pk,
    )
    assert api(t["staff"]).get(f"{BASE}/unread-count").json()["unread_count"] == 1
    to_admin = write(api(t["staff"]), t["admin"], "Question").json()["conversation_id"]
    c = ChatConversation.objects.get(pk=to_admin)
    assert (c.vendor_id, c.admin_id, c.staff_id) == (
        t["vendor"].pk,
        t["admin"].pk,
        t["staff"].pk,
    ) and to_admin != direct


@pytest.mark.parametrize(
    "who, to",
    [
        ("vendor", "rival"),
        ("vendor", "rival_staff"),
        ("vendor", "sub"),
        ("staff", "rival"),
        ("staff", "rival_staff"),
        ("staff", "sub"),
    ],
)
def test_nobody_can_write_to_a_person_they_may_not(team, who, to):
    result = write(api(team[who]), team[to]).json()
    assert result == {"status": False, "message": "You cannot send a message to this person.", "code": 200}
    assert not ChatConversation.objects.exists()


def test_an_admin_cannot_write_to_a_vendor_of_another_country_or_to_themselves_or_to_a_deleted_or_switched_off_person(
    team,
):
    assert write(api(team["admin"], country=2), team["vendor"]).json()["status"] is False
    assert write(api(team["admin"]), team["admin"]).json()["status"] is False
    User.objects.filter(pk=team["vendor"].pk).update(is_deleted=True)
    assert write(api(team["admin"]), team["vendor"]).json()["status"] is False
    User.objects.filter(pk=team["vendor"].pk).update(is_deleted=False, status=0)
    assert write(api(team["admin"]), team["vendor"]).json()["status"] is False
    assert write(api(team["admin"]), User(pk=99999)).json()["status"] is False


# ------------------------------------------------------------------------------------------------- who reads a chat
def test_only_the_two_people_write_and_others_read_only_if_they_oversee(team):
    t = team
    conv = write(api(t["staff"]), t["admin"], "Staff to admin").json()["conversation_id"]
    url = f"{BASE}/conversations/{conv}/messages"
    # the vendor of the staff member and the super admin may read it, but not write in it
    for who in ("vendor", "admin"):
        assert api(t[who]).get(url).json()["records"][0]["body"] == "Staff to admin"
    vendor = api(t["vendor"]).post(url, {"message": "butting in"}, format="json").json()
    assert vendor == {"status": False, "message": "You cannot write in this conversation.", "code": 200}
    assert api(t["admin"]).post(url, {"message": "I am the admin of it"}, format="json").json()["status"] is True
    # another vendor, someone else's staff and a sub admin who is not in it see nothing, and cannot tell it exists
    for who in ("rival", "rival_staff", "sub"):
        assert api(t[who]).get(url).json() == {"status": False, "message": "Conversation not found.", "code": 200}
        assert api(t[who]).post(url, {"message": "x"}, format="json").json()["message"] == "Conversation not found."
        assert api(t[who]).post(f"{BASE}/conversations/{conv}/seen").json()["message"] == "Conversation not found."
    assert api(t["vendor"]).get(f"{BASE}/conversations/999999/messages").json()["message"] == "Conversation not found."


def test_reading_a_chat_you_only_oversee_does_not_mark_it_read_or_count_as_unread(team):
    t = team
    conv = write(api(t["staff"]), t["admin"], "Staff to admin").json()["conversation_id"]
    assert api(t["vendor"]).get(f"{BASE}/unread-count").json()["unread_count"] == 0  # not their chat
    assert api(t["vendor"]).post(f"{BASE}/conversations/{conv}/seen").json() == {
        "status": True, "updated": 0, "unread_count": 0, "code": 200,
    }  # fmt: skip
    assert ChatMessage.objects.get(conversation=conv).read_at is None
    listed = api(t["vendor"]).get(f"{BASE}/conversations").json()["records"]
    assert [c["id"] for c in listed] == [conv] and listed[0]["unread_count"] == 0


def test_the_inbox_lists_only_conversations_with_messages_that_the_user_may_read(team):
    t = team
    mine = write(api(t["vendor"]), t["admin"], "mine").json()["conversation_id"]
    other = write(api(t["rival"]), t["admin"], "theirs").json()["conversation_id"]
    ChatConversation.objects.create(
        vendor=t["vendor"], admin=t["admin"], status="open"
    )  # an empty one, as in the old data
    inbox = lambda who: sorted(c["id"] for c in api(t[who]).get(f"{BASE}/conversations").json()["records"])  # noqa: E731
    assert inbox("vendor") == [mine] and inbox("rival") == [other] and inbox("admin") == sorted([mine, other])
    assert inbox("sub") == []
    assert api(t["admin"]).get(f"{BASE}/conversations", {"status": "done"}).json()["records"] == []


# ----------------------------------------------------------------------------------------------------- permissions
def test_chat_needs_the_chat_permission_for_sub_admins_and_staff_but_not_for_admins_and_vendors(team):
    t = team
    assert api(t["admin"]).get(f"{BASE}/contacts").status_code == 200
    assert api(t["vendor"]).get(f"{BASE}/contacts").status_code == 200
    for kind, email in (("sub_admin", "ns@example.com"), ("staff", "nst@example.com")):
        person = make(kind, email, chat=False)
        for path in ("contacts", "unread-count", "conversations"):
            assert api(person).get(f"{BASE}/{path}").status_code == 403
        assert write(api(person), t["admin"]).status_code == 403
    assert api(t["sub"]).get(f"{BASE}/contacts").status_code == 200  # this one has the permission
    assert api(t["staff"]).get(f"{BASE}/contacts").status_code == 200


def test_a_customer_and_a_signed_out_caller_are_refused(team):
    assert APIClient().get(f"{BASE}/contacts").status_code == 401
    customer = make("user", "c@example.com")
    assert api(customer).get(f"{BASE}/contacts").status_code == 403
    assert write(api(customer), team["admin"]).status_code == 403


# ------------------------------------------------------------------------------------------------------ the message
@pytest.mark.parametrize(
    "message, subject, error",
    [
        ("", "S", "The message field is required."),
        ("   ", "S", "The message field is required."),
        (None, "S", "The message field is required."),
        ("x" * 5001, "S", "The message may not be greater than 5000 characters."),
        ("hi", "s" * 256, "The subject may not be greater than 255 characters."),
    ],
)
def test_a_message_and_its_subject_are_checked(team, message, subject, error):
    result = api(team["vendor"]).post(
        f"{BASE}/conversations/start",
        {"user_id": team["admin"].pk, "message": message, "subject": subject},
        format="json",
    )
    assert result.json()["message"] == error and not ChatMessage.objects.exists()
    conv = write(api(team["vendor"]), team["admin"]).json()["conversation_id"]
    again = api(team["vendor"]).post(
        f"{BASE}/conversations/{conv}/messages", {"message": message, "subject": subject}, format="json"
    )
    assert again.json()["message"] == error


def test_what_is_typed_is_stored_as_text(team):
    write(api(team["vendor"]), team["admin"], "<script>alert(1)</script>")
    body = ChatMessage.objects.get().body
    assert body == "<script>alert(1)</script>"  # shown as text by the admin, never as markup


# --------------------------------------------------------------------------------------------- polling and paging
def test_messages_come_in_pages_and_only_the_new_ones_when_polling(team):
    vendor, admin = api(team["vendor"]), api(team["admin"])
    conv = write(vendor, team["admin"], "m1").json()["conversation_id"]
    for n in range(2, 8):
        vendor.post(f"{BASE}/conversations/{conv}/messages", {"message": f"m{n}"}, format="json")
    url = f"{BASE}/conversations/{conv}/messages"
    newest = admin.get(url, {"limit": 3}).json()
    assert [m["body"] for m in newest["records"]] == ["m5", "m6", "m7"] and newest["has_more"] is True
    older = admin.get(url, {"limit": 3, "before_id": newest["records"][0]["id"]}).json()
    assert [m["body"] for m in older["records"]] == ["m2", "m3", "m4"] and older["has_more"] is True
    oldest = admin.get(url, {"limit": 3, "before_id": older["records"][0]["id"]}).json()
    assert [m["body"] for m in oldest["records"]] == ["m1"] and oldest["has_more"] is False
    last_seen = newest["records"][-1]["id"]
    assert admin.get(url, {"after_id": last_seen}).json()["records"] == []
    vendor.post(f"{BASE}/conversations/{conv}/messages", {"message": "m8"}, format="json")
    assert [m["body"] for m in admin.get(url, {"after_id": last_seen}).json()["records"]] == ["m8"]
    assert len(admin.get(url, {"limit": 9999}).json()["records"]) == 8  # the page size is capped, not the history


# --------------------------------------------------------------------------------------------------- done and closed
def test_an_admin_can_mark_a_request_done_and_the_next_message_reopens_it_and_a_closed_one_takes_no_message(team):
    vendor, admin = api(team["vendor"]), api(team["admin"])
    conv = write(vendor, team["admin"]).json()["conversation_id"]
    url = f"{BASE}/conversations/{conv}/messages"
    admin.post(url, {"message": "Fixed", "done": True}, format="json")
    assert ChatConversation.objects.get(pk=conv).status == "done"
    assert admin.get(f"{BASE}/conversations", {"status": "done"}).json()["records"][0]["id"] == conv
    vendor.post(url, {"message": "Not fixed", "done": True}, format="json")  # a vendor cannot close it
    assert ChatConversation.objects.get(pk=conv).status == "open"
    ChatConversation.objects.filter(pk=conv).update(status="closed")
    assert vendor.post(url, {"message": "x"}, format="json").json()["message"] == "This conversation is closed."
    assert vendor.get(url).json()["conversation"]["can_write"] is False


# ------------------------------------------------------------------------------------------------ hard cases
def test_text_the_database_cannot_keep_is_cleaned_instead_of_crashing(team):
    vendor = api(team["vendor"])
    sent = write(vendor, team["admin"], "a\x00b \U0001f600 ok", subject="Su\x00bject").json()
    assert sent["status"] is True
    stored = ChatMessage.objects.get()
    assert stored.body == "ab \U0001f600 ok" and stored.subject == "Subject"
    raw = (
        '{"user_id": ' + str(team["admin"].pk) + ', "subject": "s", "message": "bad \\ud800 surrogate"}'
    )  # a browser's JSON
    lone = vendor.post(f"{BASE}/conversations/start", data=raw, content_type="application/json").json()
    assert lone["status"] is True and ChatMessage.objects.latest("id").body == "bad  surrogate"
    assert write(vendor, team["admin"], "\x00\x00").json()["message"] == "The message field is required."


@pytest.mark.parametrize("huge", ["9" * 30, "-1", "0", "abc", "1.5"])
def test_odd_ids_are_refused_without_a_server_error(team, huge):
    admin = api(team["admin"])
    assert admin.get(f"{BASE}/conversations/{huge}/messages").status_code in (200, 404)  # no 500
    result = admin.post(f"{BASE}/conversations/start", {"user_id": huge, "message": "x"}, format="json")
    assert result.status_code == 200 and result.json()["status"] is False


def test_two_old_conversations_between_the_same_people_read_as_one_chat(team):
    t = team
    old = ChatConversation.objects.create(vendor=t["vendor"], admin=t["admin"], subject="old", status="open")
    new = ChatConversation.objects.create(vendor=t["vendor"], admin=t["admin"], subject="new", status="open")
    ChatMessage.objects.create(conversation=old, sender=t["vendor"], body="first, in the old one", subject="old")
    ChatMessage.objects.create(conversation=new, sender=t["admin"], body="second, in the new one", subject="new")
    for who in ("vendor", "admin"):
        got = api(t[who]).get(f"{BASE}/conversations/{new.pk}/messages").json()["records"]
        assert [m["body"] for m in got] == ["first, in the old one", "second, in the new one"]
    contact = next(c for c in api(t["admin"]).get(f"{BASE}/contacts").json()["records"] if c["id"] == t["vendor"].pk)
    assert contact["conversation_id"] == new.pk  # the newest one is where new messages go
    again = write(api(t["vendor"]), t["admin"], "third").json()
    assert again["conversation_id"] == new.pk and ChatConversation.objects.count() == 2
    assert api(t["admin"]).get(f"{BASE}/unread-count").json()["unread_count"] == 2  # both old and new vendor messages
    assert api(t["admin"]).post(f"{BASE}/conversations/{old.pk}/seen").json()["updated"] == 2  # one read for the pair
    assert api(t["admin"]).get(f"{BASE}/unread-count").json()["unread_count"] == 0
    inbox = api(t["admin"]).get(f"{BASE}/conversations").json()["records"]
    assert [c["id"] for c in inbox] == [new.pk]  # one line for the pair


def test_nobody_can_write_to_a_person_who_has_been_deleted_or_switched_off_since(team):
    t = team
    conv = write(api(t["vendor"]), t["admin"]).json()["conversation_id"]
    User.objects.filter(pk=t["admin"].pk).update(status=0)
    got = api(t["vendor"]).get(f"{BASE}/conversations/{conv}/messages").json()
    assert got["conversation"]["can_write"] is False and got["conversation"]["write_problem"] == (
        "This person is no longer available."
    )
    url = f"{BASE}/conversations/{conv}/messages"
    assert api(t["vendor"]).post(url, {"message": "x"}, format="json").json()["message"] == (
        "This person is no longer available."
    )
    User.objects.filter(pk=t["admin"].pk).update(status=1)
    assert api(t["vendor"]).post(url, {"message": "back"}, format="json").json()["status"] is True


def test_messages_cannot_be_sent_faster_than_the_limit(team):
    vendor = api(team["vendor"])
    conv = write(vendor, team["admin"]).json()["conversation_id"]
    url = f"{BASE}/conversations/{conv}/messages"
    answers = [vendor.post(url, {"message": f"m{n}"}, format="json").json() for n in range(40)]
    assert sum(a["status"] for a in answers) == 29  # 30 in a minute, the first message was one of them
    assert answers[-1]["message"] == "You are sending messages too fast. Please wait a moment."
    assert api(team["admin"]).post(url, {"message": "still fine"}, format="json").json()["status"] is True  # per person


@pytest.mark.django_db(transaction=True)
def test_two_first_messages_sent_at_the_same_moment_make_one_conversation():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection

    from apps.chat import services

    Country.objects.get_or_create(id=1, defaults={"name": "India"})
    admin, vendor = make("admin", "race-admin@example.com"), make("vendor", "race-vendor@example.com")
    start = Barrier(2)

    def first_message(sender, other):
        try:
            start.wait(timeout=10)  # both begin together, each with no conversation to find
            return services.start_conversation(user=sender, other_id=other.pk, country_id=1, subject="Hi", body="hello")
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(first_message, admin, vendor), pool.submit(first_message, vendor, admin)]
        conversations = {r.result()[0].pk for r in results}
    assert len(conversations) == 1 and ChatConversation.objects.count() == 1
    assert ChatMessage.objects.count() == 2


def test_the_people_list_takes_a_few_queries_however_many_people_there_are(team, django_assert_max_num_queries):
    for n in range(25):
        boss = make("vendor", f"bulk{n}@example.com", f"Boss{n}")
        staff_of(boss, f"bulkstaff{n}@example.com", f"Bob{n}")
    with django_assert_max_num_queries(16):
        found = api(team["admin"]).get(f"{BASE}/contacts").json()
    assert found["total"] >= 50 and len(found["records"]) == min(found["total"], 100)
    staff_row = next(
        c for c in found["records"] if c["user_type"] == "staff" and c["email"] == "bulkstaff3@example.com"
    )
    assert staff_row["vendor_name"] == "Boss3 Z"  # an admin is told which vendor a staff member works for


def test_the_people_list_says_how_many_matched_when_it_shows_only_the_first_hundred(team):
    for n in range(105):
        make("vendor", f"many{n}@example.com", f"Many{n:03d}")
    found = api(team["admin"]).get(f"{BASE}/contacts").json()
    assert len(found["records"]) == 100 and found["total"] > 105
    narrowed = api(team["admin"]).get(f"{BASE}/contacts", {"keyword": "many104"}).json()
    assert [c["name"] for c in narrowed["records"]] == ["Many104 Z"] and narrowed["total"] == 1


def test_a_vendor_sees_who_talked_to_whom_in_the_chats_their_staff_have_with_admins(team):
    t = team
    own = write(api(t["vendor"]), t["staff"], "vendor to own staff").json()["conversation_id"]
    oversight = write(api(t["staff"]), t["admin"], "staff to admin").json()["conversation_id"]
    write(api(t["rival_staff"]), t["admin"], "someone else's staff")
    listed = {c["id"]: c for c in api(t["vendor"]).get(f"{BASE}/conversations").json()["records"]}
    assert set(listed) == {own, oversight}  # their own chat and their staff's chat with the admin, nothing else
    assert (listed[oversight]["staff_name"], listed[oversight]["admin_name"]) == ("Sam Z", "Ada Z")
    assert listed[own]["admin_id"] is None and listed[own]["admin_name"] is None


# ------------------------------------------------------------------------------------------------------- live chat
@pytest.fixture
def pushed(monkeypatch):
    """The events that would be pushed, as (user id, event) pairs, without needing the channel layer."""
    from apps.chat import live

    sent: list[tuple[int, dict]] = []
    monkeypatch.setattr(live, "_send", lambda user_id, event: sent.append((user_id, event)))
    return sent


def test_a_new_message_is_pushed_to_the_two_people_and_to_the_vendor_overseeing(
    team, pushed, django_capture_on_commit_callbacks
):
    t = team
    with django_capture_on_commit_callbacks(execute=True):
        write(api(t["staff"]), t["admin"], "live one")
    by_user = {user_id: event for user_id, event in pushed}
    assert set(by_user) == {t["staff"].pk, t["admin"].pk, t["vendor"].pk}  # nobody else hears of it
    assert by_user[t["admin"].pk]["unread_count"] == 1 and by_user[t["admin"].pk]["oversight"] is False
    assert by_user[t["staff"].pk]["record"]["is_me"] is True and by_user[t["admin"].pk]["record"]["is_me"] is False
    assert by_user[t["vendor"].pk]["oversight"] is True and by_user[t["vendor"].pk]["unread_count"] == 0


def test_nothing_is_pushed_for_a_message_that_was_not_saved(team, pushed, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=False):
        write(api(team["vendor"]), team["admin"], "kept")
    assert pushed == []  # the push waits for the commit, which these tests never ran


def test_reading_pushes_seen_to_the_writer_and_a_cleared_badge_to_the_reader(
    team, pushed, django_capture_on_commit_callbacks
):
    t = team
    conv = write(api(t["vendor"]), t["admin"], "hello").json()["conversation_id"]
    pushed.clear()
    with django_capture_on_commit_callbacks(execute=True):
        api(t["admin"]).post(f"{BASE}/conversations/{conv}/seen")
    events = {user_id: event for user_id, event in pushed}
    assert set(events) == {t["vendor"].pk, t["admin"].pk}
    assert events[t["vendor"].pk]["type"] == "seen" and events[t["vendor"].pk]["by_me"] is False
    assert events[t["admin"].pk]["by_me"] is True and events[t["admin"].pk]["unread_count"] == 0
    pushed.clear()
    with django_capture_on_commit_callbacks(execute=True):
        api(t["admin"]).post(f"{BASE}/conversations/{conv}/seen")
    assert pushed == []  # nothing new was read, nothing to tell


def test_a_failing_channel_layer_never_stops_a_message(team, monkeypatch, django_capture_on_commit_callbacks):
    from apps.chat import live

    monkeypatch.setattr(live, "_send", lambda *a: (_ for _ in ()).throw(RuntimeError("redis is down")))
    with django_capture_on_commit_callbacks(execute=True):
        sent = write(api(team["vendor"]), team["admin"], "still sent")
    assert sent.json()["status"] is True


def test_a_socket_ticket_is_one_use_and_only_for_people_who_may_chat(team):
    from apps.chat import tickets

    token = lambda who: __import__("apps.authn.tokens", fromlist=["x"]).read_token(issue_token(who)[0])  # noqa: E731
    stored = token(team["vendor"])
    ticket = api(team["vendor"]).post(f"{BASE}/socket-ticket").json()["ticket"]
    assert len(ticket) >= 40 and tickets.redeem_ticket(ticket) is not None
    assert tickets.redeem_ticket(ticket) is None  # used
    assert tickets.redeem_ticket("x" * 43) is None and tickets.redeem_ticket(None) is None
    ticket = tickets.issue_ticket(stored)
    stored.revoked_at = __import__("django.utils.timezone", fromlist=["x"]).now()
    stored.save()
    assert tickets.redeem_ticket(ticket) is None  # signed out meanwhile
    assert api(make("staff", "nochat@example.com", chat=False)).post(f"{BASE}/socket-ticket").status_code == 403
    assert APIClient().post(f"{BASE}/socket-ticket").status_code == 401


# ---------------------------------------------------------------------------------------------------------- tidy_chat
def test_tidy_merges_a_pairs_split_conversations_and_deletes_empty_ones_only_when_applied(team):
    from apps.chat.tidy import tidy

    t = team
    first = write(api(t["vendor"]), t["admin"], "one").json()["conversation_id"]
    # the old system's leftovers: a second conversation of the same pair holding a message, and empty ones
    second = ChatConversation.objects.create(vendor=t["vendor"], admin=t["admin"], status="open")
    ChatMessage.objects.create(conversation=second, sender=t["admin"], body="two", created_at=second.created_at)
    ChatConversation.objects.create(vendor=t["rival"], admin=t["admin"], status="open")
    other = write(api(t["rival_staff"]), t["admin"], "unrelated").json()["conversation_id"]

    dry = tidy(apply=False)
    assert (dry.pairs_merged, dry.messages_moved, dry.empty_deleted) == (1, 1, 1)
    assert ChatConversation.objects.count() == 4  # a report changes nothing

    done = tidy(apply=True)
    assert (done.pairs_merged, done.messages_moved, done.empty_deleted) == (1, 1, 1)
    kept = ChatConversation.objects.get(pk=second.pk)  # the one with the newest message
    assert sorted(ChatMessage.objects.filter(conversation=kept).values_list("body", flat=True)) == ["one", "two"]
    assert sorted(ChatConversation.objects.values_list("pk", flat=True)) == sorted([kept.pk, other])
    assert not ChatConversation.objects.filter(pk=first).exists()
    # the chat reads the same as before, now from one conversation
    shown = api(t["vendor"]).get(f"{BASE}/conversations/{kept.pk}/messages").json()["records"]
    assert [m["body"] for m in shown] == ["one", "two"]
    assert tidy(apply=True) == type(done)()  # nothing left to do


def test_a_socket_ticket_is_never_cached_and_asking_for_many_is_limited(team):
    first = api(team["vendor"]).post(f"{BASE}/socket-ticket")
    assert first["Cache-Control"] == "no-store"
    answers = [api(team["vendor"]).post(f"{BASE}/socket-ticket").json() for _ in range(25)]
    assert answers[-1] == {"status": False, "message": "Too many attempts. Please wait a moment.", "code": 200}
    assert api(team["admin"]).post(f"{BASE}/socket-ticket").json()["status"] is True  # the limit is per person
    assert api(team["rival"]).get(f"{BASE}/socket-ticket").status_code == 405  # a ticket is only ever made by POST


def test_someone_who_wrote_from_another_country_stays_in_the_list_so_the_badge_can_be_followed(team):
    t = team
    far = staff_of(make("vendor", "far-vendor@example.com", "Far", country=2), "far-staff@example.com", "Fay")
    far.country_id = 2
    far.save()
    assert write(api(far), t["admin"], "hello from Panama").json()["status"] is True
    assert api(t["admin"], country=1).get(f"{BASE}/unread-count").json()["unread_count"] == 1
    found = api(t["admin"], country=1).get(f"{BASE}/contacts").json()["records"]
    row = next(c for c in found if c["id"] == far.pk)  # listed although the admin is looking at India
    assert row["unread_count"] == 1 and row["conversation_id"] is not None
    assert t["rival"].pk in ids(api(t["admin"], country=1))  # the usual people are still there
    # and someone with no conversation from another country is still not offered
    stranger = staff_of(make("vendor", "s-vendor@example.com", "Sol", country=2), "stranger@example.com", "Stu")
    stranger.country_id = 2
    stranger.save()
    assert stranger.pk not in ids(api(t["admin"], country=1))
