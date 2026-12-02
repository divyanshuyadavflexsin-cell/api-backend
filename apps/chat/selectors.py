"""Reading chat: the people to write to, a conversation's messages and the unread count."""

from django.db.models import Count, Max, OuterRef, Q, Subquery

from apps.accounts.models import StaffMember, User
from apps.accounts.role_selectors import person_names
from apps.accounts.staff_scopes import staff_users_visible_to
from apps.common.api import laravel_datetime
from apps.payments.payment_history import vendor_of_staff
from apps.vendors.vendor_scopes import vendors_visible_to

from .models import ChatConversation, ChatMessage
from .rules import PLATFORM, can_read, can_write, parties, party_filter, write_problem
from .services import pair_of

MESSAGE_PAGE = 50
MAX_PAGE = 200
CONTACT_LIMIT = 100


def _name(names: dict[str, str], user: User) -> str:
    return names.get(str(user.pk)) or user.email


def _candidates(user: User, country_id: int):
    """Everyone this user may start a chat with (the rule of `rules.resolve_other`, as a list)."""
    if user.user_type in PLATFORM:
        vendors = vendors_visible_to(user, country_id)
        staff = staff_users_visible_to(user, country_id)
        return User.objects.filter(Q(pk__in=vendors.values("pk")) | Q(pk__in=staff.values("pk")))
    if user.user_type == "vendor":
        staff = staff_users_visible_to(user, user.country_id)
        return User.objects.filter(Q(pk__in=staff.values("pk")) | Q(user_type="admin", is_deleted=False))
    boss = vendor_of_staff(user) if user.user_type == "staff" else None
    return User.objects.filter(Q(user_type="admin", is_deleted=False) | Q(pk=boss.pk if boss else 0))


def _threads_of(user: User) -> dict[int, dict]:
    """For each person the user has a conversation with: its id, unread count and last message time."""
    rows = (
        ChatConversation.objects.filter(party_filter(user), chatmessage__isnull=False)
        .annotate(
            unread=Count(
                "chatmessage",
                filter=Q(chatmessage__read_at__isnull=True) & ~Q(chatmessage__sender_id=user.pk),
                distinct=True,
            ),
            newest=Max("chatmessage__created_at"),
            newest_id=Max("chatmessage__id"),
        )
        .order_by("newest_id")
    )
    out: dict[int, dict] = {}
    for conversation in rows:
        (other,) = parties(conversation) - {user.pk} or {None}
        if other is not None:  # a later conversation with the same person replaces an older one
            out[other] = {
                "conversation_id": conversation.pk,
                "unread_count": conversation.unread,
                "last_message_at": conversation.newest,
                "last_message_id": conversation.newest_id,
            }
    return out


def _vendor_names(staff_ids: list[int]) -> dict[int, str]:
    """For each staff member, the name of the vendor who created them (two queries for all of them)."""
    boss_of: dict[int, int] = {}
    for user_id, created_by in (
        StaffMember.objects.filter(user_id__in=staff_ids, is_deleted=False)
        .order_by("id")
        .values_list("user_id", "created_by")
    ):
        if str(created_by or "").isdigit():
            boss_of[user_id] = int(created_by)
    names = person_names(list(set(boss_of.values())))
    return {staff: names[str(boss)] for staff, boss in boss_of.items() if names.get(str(boss))}


def contacts(*, user: User, country_id: int, keyword: str = "", limit: int = CONTACT_LIMIT) -> dict:
    """The people the user may write to, those with a conversation first. `total` is how many matched, so the screen can
    say when only the first `limit` are shown."""
    threads = _threads_of(user)
    # the people of the chosen country, plus anyone already talking with the user (whatever their country): a message
    # counted on the badge must always be reachable from the list
    wanted = Q(pk__in=_candidates(user, country_id).values("pk")) | Q(pk__in=list(threads))
    people = list(User.objects.filter(wanted, is_deleted=False).exclude(pk=user.pk))
    names = person_names([p.pk for p in people])
    found = [p for p in people if not keyword or _matches(keyword, f"{_name(names, p)} {p.email}")]
    rows = [
        {
            "id": p.pk,
            "name": _name(names, p),
            "email": p.email,
            "user_type": p.user_type,
            "vendor_name": None,
            "conversation_id": threads.get(p.pk, {}).get("conversation_id"),
            "unread_count": threads.get(p.pk, {}).get("unread_count", 0),
            "last_message_at": laravel_datetime(threads.get(p.pk, {}).get("last_message_at")),
            "_order": threads.get(p.pk, {}).get("last_message_id") or 0,
        }
        for p in found
    ]
    rows.sort(key=lambda r: (-(r["unread_count"] > 0), -r["_order"], r["name"].lower()))
    shown = rows[:limit]
    if user.user_type in PLATFORM:  # an admin sees which vendor each staff member works for (only for the ones shown)
        vendors = _vendor_names([r["id"] for r in shown if r["user_type"] == "staff"])
        for r in shown:
            r["vendor_name"] = vendors.get(r["id"])
    for r in shown:
        r.pop("_order")
    return {"records": shown, "total": len(rows)}


def _matches(keyword: str, text: str) -> bool:
    haystack = text.lower()
    return all(word in haystack for word in keyword.lower().split())


def _message_record(message: ChatMessage, me: User, names: dict[str, str]) -> dict:
    sender = message.sender
    return {
        "id": message.pk,
        "conversation_id": message.conversation_id,
        "sender_id": message.sender_id,
        "sender_name": _name(names, sender),
        "sender_user_type": sender.user_type,
        "body": message.body,
        "subject": message.subject,
        "read_at": laravel_datetime(message.read_at),
        "created_at": laravel_datetime(message.created_at),
        "is_me": message.sender_id == me.pk,
    }


def message_record(message: ChatMessage, me: User) -> dict:
    return _message_record(message, me, person_names([message.sender_id]))


def messages(*, user: User, conversation_id: int, after_id: int = 0, before_id: int = 0, limit: int = MESSAGE_PAGE):
    """The newest `limit` messages, oldest first. `after_id` gives only the newer ones (polling), `before_id` older."""
    conversation = ChatConversation.objects.filter(pk=conversation_id).first()
    if conversation is None or not can_read(user, conversation):
        return None
    limit = max(1, min(MAX_PAGE, limit))
    qs = ChatMessage.objects.filter(conversation__in=pair_of(conversation)).select_related("sender")
    if after_id:
        rows = list(qs.filter(pk__gt=after_id).order_by("pk")[:MAX_PAGE])
        more = False
    else:
        if before_id:
            qs = qs.filter(pk__lt=before_id)
        newest_first = list(qs.order_by("-pk")[: limit + 1])
        more, rows = len(newest_first) > limit, list(reversed(newest_first[:limit]))
    names = person_names([m.sender_id for m in rows] + [conversation.vendor_id, conversation.admin_id or 0])
    return {
        "conversation": {
            "id": conversation.pk,
            "subject": conversation.subject,
            "status": conversation.status,
            "vendor_id": conversation.vendor_id,
            "admin_id": conversation.admin_id,
            "staff_id": conversation.staff_id,
            "can_write": can_write(user, conversation),
            "write_problem": write_problem(user, conversation),
        },
        "records": [_message_record(m, user, names) for m in rows],
        "has_more": more,
    }


def unread_count(user: User) -> int:
    """Messages the user has not read, in the conversations they are one of the two people in."""
    return (
        ChatMessage.objects.filter(conversation__in=ChatConversation.objects.filter(party_filter(user)), read_at=None)
        .exclude(sender_id=user.pk)
        .count()
    )


def conversations(*, user: User, status: str = "", limit: int = 50) -> list[dict]:
    """Conversations with at least one message that the user may read, newest first (the inbox view)."""
    qs = ChatConversation.objects.filter(chatmessage__isnull=False).distinct()
    if user.user_type != "admin":
        qs = qs.filter(party_filter(user) | Q(vendor_id=user.pk, staff__isnull=False))
    if status:
        qs = qs.filter(status=status)
    last = ChatMessage.objects.filter(conversation=OuterRef("pk")).order_by("-pk")
    qs = qs.annotate(
        last_body=Subquery(last.values("body")[:1]),
        last_at=Subquery(last.values("created_at")[:1]),
        last_id=Subquery(last.values("pk")[:1]),
        unread=Count(
            "chatmessage",
            filter=Q(chatmessage__read_at__isnull=True) & ~Q(chatmessage__sender_id=user.pk),
            distinct=True,
        ),
    ).order_by("-last_id")  # by the last message, not its time: old rows can lack one
    rows: dict[tuple, dict] = {}
    for c in qs:  # one line per pair of people: the newest conversation, with the unread of all of them
        key = (c.vendor_id, c.admin_id, c.staff_id)
        unread = c.unread if user.pk in parties(c) else 0
        if key in rows:
            rows[key]["unread_count"] += unread
            continue
        rows[key] = {
            "id": c.pk,
            "subject": c.subject,
            "status": c.status,
            "vendor_id": c.vendor_id,
            "admin_id": c.admin_id,
            "staff_id": c.staff_id,
            "last_message_body": c.last_body,
            "last_message_at": laravel_datetime(c.last_at),
            "unread_count": unread,
        }
    shown = list(rows.values())[:limit]
    names = person_names([pk for r in shown for pk in (r["admin_id"], r["staff_id"]) if pk])
    for r in shown:  # the screen names the two people (an overseeing vendor needs to know who talked to whom)
        r["admin_name"] = names.get(str(r["admin_id"])) if r["admin_id"] else None
        r["staff_name"] = names.get(str(r["staff_id"])) if r["staff_id"] else None
    return shown
