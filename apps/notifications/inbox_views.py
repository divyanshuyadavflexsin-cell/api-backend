"""Notification inbox endpoints of the storefront (Phase 5). Signed-in shoppers, their own notifications only."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, body, language_id, positive_int, value

from . import inbox_selectors as reads
from . import inbox_services as service

TRUE_WORDS = (True, 1, "1", "true", "True")


class _Inbox(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"


class NotificationListView(_Inbox):
    """GET notification/list?limit=&page=&sortby= (also get-notifications, the name the storefront calls)"""

    def get(self, request):
        per_page = positive_int(value(request, "limit"), 10, 100)
        page = positive_int(value(request, "page"), 1, 100_000)
        lang = language_id(request)
        rows, total = reads.inbox(
            request.user,
            language_id=lang,
            window=reads.window_of(value(request, "sortby")),
            per_page=per_page,
            offset=(page - 1) * per_page,
        )
        return Response(
            {
                "status": True,
                "paginate": {"total_records": total, "current_page_records": len(rows)},
                "unread_count": reads.unread_count(request.user, lang),
                "data": rows,
                "code": 200,
            }
        )


class NotificationUpdateView(_Inbox):
    """POST notification/update {is_deleted: true, notification_id} deletes one; {is_deleted: false} marks all read."""

    def post(self, request):
        data, language = body(request), language_of(value(request, "language_code", "en"))
        if data.get("is_deleted") in (None, ""):
            return fail(required("is deleted", language))
        if data.get("is_deleted") in TRUE_WORDS:
            if data.get("notification_id") in (None, ""):
                return fail(required("notification id", language))
            notification_id = ascii_int(data.get("notification_id"))
            if not notification_id:
                return fail(say("Notification not found", language))
            try:
                service.delete(request.user, notification_id)
            except service.InboxError as error:
                return fail(say(str(error), language))
            return Response(
                {"status": True, "message": say("Notification deleted Successfully", language), "code": 200}
            )
        service.mark_all_read(request.user)
        return Response({"status": True, "message": say("Notifications updated Successfully", language), "code": 200})
