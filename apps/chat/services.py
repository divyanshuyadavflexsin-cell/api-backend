"""Starting a conversation, sending a message and marking messages as seen."""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.accounts.models import User
from apps.common.attempts import bump

from . import live
from .models import ChatConversation, ChatConversationParticipant, ChatMessage
from .rules import ChatError, can_read, parties, resolve_other, thread_key, write_problem

NOT_FOUND = "Conversation not found."
SEND_LIMIT = 30  # messages a person may send in a minute
SEND_WINDOW = 60


def _text(raw) -> str:
    """The text as the database can keep it: a NUL character or a lone surrogate (a browser can send both) would make
    PostgreSQL refuse the row, which used to be a server error."""
    return str(raw).replace("\x00", "").encode("utf-8", "ignore").decode("utf-8").strip() if raw is not None else ""


def _not_too_fast(user) -> None:
    if bump(f"chat-send:{user.pk}", SEND_WINDOW) > SEND_LIMIT:
        raise ChatError("You are sending messages too fast. Please wait a moment.")


def pair_of(conversation: ChatConversation):
    """Every conversation between the same two people. The old data holds several for one pair: they are one chat."""
    return ChatConversation.objects.filter(
        vendor_id=conversation.vendor_id, admin_id=conversation.admin_id, staff_id=conversation.staff_id
    )


def _clean_subject(raw) -> str | None:
    text = _text(raw)
    if len(text) > 255:
        raise ChatError("The subject may not be greater than 255 characters.")
    return text or None


def _clean_body(raw) -> str:
    text = _text(raw)
    if not text:
        raise ChatError("The message field is required.")
    if len(text) > 5000:
        raise ChatError("The message may not be greater than 5000 characters.")
    return text


def latest_thread(vendor_id: int, admin_id: int | None, staff_id: int | None) -> ChatConversation | None:
    """The conversation of this pair: the one with the newest message (the old data holds many empty duplicates)."""
    found = ChatConversation.objects.filter(vendor_id=vendor_id, admin_id=admin_id, staff_id=staff_id)
    return found.annotate(newest=Max("chatmessage__id")).order_by("-newest", "-id").first()


def _add_message(conversation: ChatConversation, sender, body: str, subject: str | None) -> ChatMessage:
    now = timezone.now()
    message = ChatMessage.objects.create(
        conversation=conversation,
        sender=sender,
        body=body,
        subject=subject or conversation.subject,
        created_at=now,
        updated_at=now,
    )
    conversation.last_message_at, conversation.updated_at, conversation.status = now, now, "open"
    if subject:
        conversation.subject = subject
    conversation.save(update_fields=["last_message_at", "updated_at", "status", "subject"])
    transaction.on_commit(lambda: live.message_created(message.pk), robust=True)  # once it is saved
    return message


@transaction.atomic
def start_conversation(*, user, other_id: int, country_id: int, subject, body) -> tuple[ChatConversation, ChatMessage]:
    """The first message to a person, or the next one when the two already have a conversation."""
    body, subject = _clean_body(body), _clean_subject(subject)
    _not_too_fast(user)
    other = resolve_other(user, other_id, country_id)
    vendor_id, admin_id, staff_id = thread_key(user, other)
    # one writer at a time per vendor, so two first messages sent together make one conversation, not two
    User.objects.select_for_update().filter(pk=vendor_id).first()
    conversation = latest_thread(vendor_id, admin_id, staff_id)
    now = timezone.now()
    if conversation is None:
        conversation = ChatConversation.objects.create(
            vendor_id=vendor_id,
            admin_id=admin_id,
            staff_id=staff_id,
            requester=user,
            created_by=user.pk,
            subject=subject,
            status="open",
            created_at=now,
            updated_at=now,
        )
    elif (problem := write_problem(user, conversation)) is not None:
        raise ChatError(problem)
    ChatConversationParticipant.objects.bulk_create(
        [
            ChatConversationParticipant(conversation=conversation, user_id=pk, created_at=now, updated_at=now)
            for pk in parties(conversation)
        ],
        ignore_conflicts=True,
    )
    return conversation, _add_message(conversation, user, body, subject)


def _conversation(user, conversation_id: int, *, write: bool) -> ChatConversation:
    conversation = ChatConversation.objects.filter(pk=conversation_id).first()
    if conversation is None or not can_read(user, conversation):
        raise ChatError(NOT_FOUND)  # the same words whether it exists or not: no hint about other people's chats
    if write and (problem := write_problem(user, conversation)) is not None:
        raise ChatError(problem)
    return conversation


@transaction.atomic
def send_message(*, user, conversation_id: int, body, subject=None, done: bool = False) -> ChatMessage:
    conversation = _conversation(user, conversation_id, write=True)
    _not_too_fast(user)
    message = _add_message(conversation, user, _clean_body(body), _clean_subject(subject))
    if done and user.user_type in ("admin", "sub_admin"):
        conversation.status = "done"  # the admin marks the request as dealt with; the next message reopens it
        conversation.save(update_fields=["status"])
    return message


def mark_seen(*, user, conversation_id: int) -> dict:
    """Marks what the other person wrote as read. Only the two people in a conversation do this: an overseeing admin or
    vendor reading it does not."""
    conversation = _conversation(user, conversation_id, write=False)
    if user.pk not in parties(conversation):
        return {"updated": 0, "unread_count": 0}
    now = timezone.now()
    updated = (
        ChatMessage.objects.filter(conversation__in=pair_of(conversation), read_at__isnull=True)
        .exclude(sender_id=user.pk)
        .update(read_at=now, updated_at=now)
    )
    if updated:
        transaction.on_commit(lambda: live.messages_seen(conversation, user.pk), robust=True)
    return {"updated": updated, "unread_count": 0}
