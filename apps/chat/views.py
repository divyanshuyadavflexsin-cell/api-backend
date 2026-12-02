from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.policy import PANEL_USER
from apps.common.api import country_id_from, fail, ok

from . import selectors, services
from .rules import ChatError, chat_allowed


class ChatView(APIView):
    """Every chat endpoint: any panel user passes the gate, then chat itself decides (admins and vendors always, sub
    admins and staff with the Chat permission)."""

    policy = PANEL_USER

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not chat_allowed(request.user):
            raise PermissionDenied()


def _int(value, default: int = 0) -> int:
    text = str(value if value is not None else "")
    return int(text) if text.isdigit() else default


class ContactsView(ChatView):
    """GET chat/contacts?keyword=: the people the user may write to, with the unread count of each."""

    def get(self, request):
        rows = selectors.contacts(
            user=request.user,
            country_id=country_id_from(request),
            keyword=request.query_params.get("keyword", "").strip(),
        )
        return ok(records=rows)


class UnreadCountView(ChatView):
    """GET chat/unread-count: the number on the chat icon."""

    def get(self, request):
        return ok(unread_count=selectors.unread_count(request.user))


class ConversationListView(ChatView):
    """GET chat/conversations: the conversations the user may read (an inbox)."""

    def get(self, request):
        return ok(records=selectors.conversations(user=request.user, status=request.query_params.get("status", "")))


class StartConversationView(ChatView):
    """POST chat/conversations/start {user_id, subject, message}: write to a person, starting the conversation when the
    two have none. The old names `vendor_id`, `staff_id` and `admin_id` name the other person too."""

    def post(self, request):
        data = request.data
        other = next(
            (_int(data.get(k)) for k in ("user_id", "vendor_id", "staff_id", "admin_id") if _int(data.get(k))), 0
        )
        try:
            conversation, message = services.start_conversation(
                user=request.user,
                other_id=other,
                country_id=country_id_from(request),
                subject=data.get("subject"),
                body=data.get("message"),
            )
        except ChatError as error:
            return fail(str(error))
        return ok(
            "Message sent.",
            conversation_id=conversation.pk,
            record=selectors.message_record(message, request.user),
        )


class MessagesView(ChatView):
    """GET chat/conversations/<id>/messages (?after_id, ?before_id, ?limit). POST: {message, subject?, done?}."""

    def get(self, request, conversation_id: int):
        q = request.query_params
        found = selectors.messages(
            user=request.user,
            conversation_id=conversation_id,
            after_id=_int(q.get("after_id")),
            before_id=_int(q.get("before_id")),
            limit=_int(q.get("limit"), selectors.MESSAGE_PAGE),
        )
        return fail(services.NOT_FOUND) if found is None else ok(**found)

    def post(self, request, conversation_id: int):
        try:
            message = services.send_message(
                user=request.user,
                conversation_id=conversation_id,
                body=request.data.get("message"),
                subject=request.data.get("subject"),
                done=request.data.get("done") in (True, 1, "1", "true"),
            )
        except ChatError as error:
            return fail(str(error))
        return Response({"status": True, "record": selectors.message_record(message, request.user), "code": 200})


class SeenView(ChatView):
    """POST chat/conversations/<id>/seen: the messages the other person wrote are read."""

    def post(self, request, conversation_id: int):
        try:
            return ok(**services.mark_seen(user=request.user, conversation_id=conversation_id))
        except ChatError as error:
            return fail(str(error))
