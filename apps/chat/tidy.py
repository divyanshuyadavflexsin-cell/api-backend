"""Tidying the chat tables the old system left behind.

The Laravel chat made a conversation whenever a screen was opened, so most rows are empty, and a pair of people could
have several conversations with their messages split between them. The new code already reads such a pair as one chat
(`services.pair_of`); this makes the database say the same: one conversation per pair, with all its messages, and no
empty ones. A conversation written by the new code always has its first message in the same transaction, so an empty one
is always a leftover.
"""

from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max

from .models import ChatConversation, ChatMessage


@dataclass
class TidyReport:
    empty_deleted: int = 0
    pairs_merged: int = 0
    messages_moved: int = 0
    conversations_removed_by_merge: int = 0


def tidy(*, apply: bool) -> TidyReport:
    """Merges the split conversations of each pair into the one with the newest message, then deletes the empty ones.
    With `apply=False` nothing is written: the report says what would be."""
    report = TidyReport()
    with transaction.atomic():
        by_pair: dict[tuple, list[ChatConversation]] = defaultdict(list)
        for c in ChatConversation.objects.annotate(newest=Max("chatmessage__id")).order_by("id"):
            by_pair[(c.vendor_id, c.admin_id, c.staff_id)].append(c)
        for group in by_pair.values():
            with_messages = [c for c in group if c.newest is not None]
            if len(with_messages) > 1:
                keep = max(with_messages, key=lambda c: (c.newest, c.id))
                others = [c for c in with_messages if c.pk != keep.pk]
                moved = ChatMessage.objects.filter(conversation__in=others)
                report.pairs_merged += 1
                report.messages_moved += moved.count()
                report.conversations_removed_by_merge += len(others)
                if apply:
                    moved.update(conversation=keep)
                    latest = ChatMessage.objects.filter(conversation=keep).aggregate(t=Max("created_at"))["t"]
                    ChatConversation.objects.filter(pk=keep.pk).update(last_message_at=latest)
                    ChatConversation.objects.filter(pk__in=[c.pk for c in others]).delete()  # participants go with them
        empty = ChatConversation.objects.filter(chatmessage__isnull=True)
        report.empty_deleted = empty.count()
        if apply:
            empty.delete()
        else:
            transaction.set_rollback(True)
    return report
