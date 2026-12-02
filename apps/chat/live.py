"""Pushing chat events to the people who have the admin open, over the channel layer.

Every connected person joins the group `chat-user-<id>`. When a message is written or read, the people it concerns each
get a small event (their own copy: `is_me` and the unread count differ per person). The socket only brings news; writing
and reading still go through the normal API, so every rule and limit there applies. If the channel layer is missing or
down, nothing here raises: the screens fall back to polling.
"""

import logging

from asgiref.sync import async_to_sync

from .models import ChatConversation, ChatMessage

log = logging.getLogger(__name__)


def group_name(user_id: int) -> str:
    return f"chat-user-{user_id}"


def _send(user_id: int, event: dict) -> None:
    try:
        from channels.layers import get_channel_layer
    except ImportError:  # the live chat packages are not installed: polling only
        return
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        async_to_sync(layer.group_send)(group_name(user_id), {"type": "chat.event", "event": event})
    except Exception:  # a push is a convenience, never a reason for a message to fail
        log.warning("chat push to user %s failed", user_id, exc_info=True)


def audience(conversation: ChatConversation) -> set[int]:
    """Everyone who sees this conversation live: its two people, and the vendor overseeing a staff-and-admin chat."""
    from .rules import parties

    people = set(parties(conversation))
    if conversation.staff_id and conversation.admin_id:
        people.add(conversation.vendor_id)
    return people


def message_created(message_id: int) -> None:
    from apps.accounts.models import User

    from .rules import parties
    from .selectors import message_record, unread_count

    message = ChatMessage.objects.select_related("sender", "conversation").filter(pk=message_id).first()
    if message is None:
        return
    conversation = message.conversation
    for person in User.objects.filter(pk__in=audience(conversation)):
        _send(
            person.pk,
            {
                "type": "message",
                "conversation_id": conversation.pk,
                "record": message_record(message, person),
                "oversight": person.pk not in parties(conversation),
                "unread_count": unread_count(person),
            },
        )


def messages_seen(conversation: ChatConversation, reader_id: int) -> None:
    """The reader read what the other wrote: the writer sees "Seen", the reader's other windows drop the badge."""
    from apps.accounts.models import User

    from .rules import parties
    from .selectors import unread_count

    for person in User.objects.filter(pk__in=audience(conversation)):
        _send(
            person.pk,
            {
                "type": "seen",
                "conversation_id": conversation.pk,
                "by_me": person.pk == reader_id,
                "oversight": person.pk not in parties(conversation),
                "unread_count": unread_count(person),
            },
        )
