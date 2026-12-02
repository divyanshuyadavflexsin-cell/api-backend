"""Who may use chat, who may talk to whom, and who may read or write a conversation.

The Laravel chat decided this with a 2,200 line controller full of "legacy fallback" branches, and its checks for admins
were missing (any admin could open any conversation by its id). Here there are three small rules:

* Chat is open to admins and vendors always, and to sub admins and staff only with the Chat permission.
* A chat is between exactly two people: a vendor and an admin, a vendor and one of their staff, or a staff member and
  an admin. A conversation stores them as (vendor, admin, staff): vendor and admin, vendor and staff, or staff and admin
  (with the vendor the staff member works for).
* The two people in a conversation read and write it. A vendor can also READ the chats between their staff and the
  admins. A super admin can READ every conversation. Nobody else sees it.
"""

from django.db.models import Q

from apps.accounts.models import User
from apps.accounts.staff_scopes import staff_users_visible_to
from apps.authn.authentication import account_is_active
from apps.authn.policy import can
from apps.payments.payment_history import vendor_of_staff
from apps.vendors.vendor_scopes import vendors_visible_to

from .models import ChatConversation

PLATFORM = ("admin", "sub_admin")


class ChatError(ValueError):
    """A refusal with a message that is safe to show."""


def chat_allowed(user) -> bool:
    """May this user open chat at all?"""
    if user.user_type in ("admin", "vendor"):
        return True
    if user.user_type in ("sub_admin", "staff"):
        return can(user, "Chat", "VIEW")
    return False


def parties(conversation: ChatConversation) -> set[int]:
    """The two people the conversation is between."""
    if conversation.staff_id and conversation.admin_id:
        return {conversation.staff_id, conversation.admin_id}
    if conversation.staff_id:
        return {conversation.vendor_id, conversation.staff_id}
    return {conversation.vendor_id, conversation.admin_id} - {None}


def party_filter(user) -> Q:
    """The conversations the user is one of the two people in (the same rule as `parties`, for a query)."""
    me = user.pk
    return (
        (Q(staff__isnull=False, admin__isnull=False) & (Q(staff_id=me) | Q(admin_id=me)))
        | (Q(staff__isnull=False, admin__isnull=True) & (Q(vendor_id=me) | Q(staff_id=me)))
        | (Q(staff__isnull=True) & (Q(vendor_id=me) | Q(admin_id=me)))
    )


def can_read(user, conversation: ChatConversation) -> bool:
    if user.pk in parties(conversation):
        return True
    if user.user_type == "admin":
        return True  # the super admin oversees every conversation
    # a vendor oversees the chats their staff have with the admins
    return user.user_type == "vendor" and conversation.vendor_id == user.pk and conversation.staff_id is not None


def write_problem(user, conversation: ChatConversation) -> str | None:
    """Why the user cannot write in this conversation, or None when they can."""
    if user.pk not in parties(conversation):
        return "You cannot write in this conversation."
    if conversation.status == "closed":
        return "This conversation is closed."
    others = User.objects.filter(pk__in=parties(conversation) - {user.pk})
    if any(not _active(person) for person in others) or others.count() != len(parties(conversation) - {user.pk}):
        return "This person is no longer available."  # deleted or switched off since the conversation began
    return None


def can_write(user, conversation: ChatConversation) -> bool:
    return write_problem(user, conversation) is None


def _active(user: User | None) -> bool:
    return user is not None and not user.is_deleted and account_is_active(user)


def resolve_other(me: User, other_id: int, country_id: int) -> User:
    """The person `me` wants to write to, checked against who `me` may talk to. Raises ChatError."""
    other = User.objects.filter(pk=other_id).first()
    refusal = ChatError("You cannot send a message to this person.")
    if other is None or other.pk == me.pk or not _active(other):
        raise refusal
    if me.user_type in PLATFORM:
        reachable = (
            vendors_visible_to(me, country_id).filter(pk=other.pk).exists()
            or staff_users_visible_to(me, country_id).filter(pk=other.pk).exists()
        )
        if reachable:
            return other
    elif me.user_type == "vendor":
        if other.user_type == "admin":
            return other
        if staff_users_visible_to(me, me.country_id).filter(pk=other.pk).exists():
            return other
    elif me.user_type == "staff":
        boss = vendor_of_staff(me)
        if other.user_type == "admin" or (boss is not None and other.pk == boss.pk):
            return other
    raise refusal


def thread_key(me: User, other: User) -> tuple[int, int | None, int | None]:
    """(vendor, admin, staff) of the conversation between two people."""
    pair = {me.user_type: me, other.user_type: other}
    if "staff" in pair and (me.user_type in PLATFORM or other.user_type in PLATFORM):
        staff = pair["staff"]
        admin = me if me.user_type in PLATFORM else other
        boss = vendor_of_staff(staff)
        return (boss.pk if boss else staff.pk), admin.pk, staff.pk  # a staff member with no vendor stands in for it
    if "staff" in pair:
        vendor = me if me.user_type == "vendor" else other
        return vendor.pk, None, pair["staff"].pk
    vendor = me if me.user_type == "vendor" else other
    admin = me if me.user_type in PLATFORM else other
    return vendor.pk, admin.pk, None
