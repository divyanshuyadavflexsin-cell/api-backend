"""Store follow endpoints of the storefront (Phase 5). Signed-in shoppers act on their own follows only."""

from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authn.policy import AUTHENTICATED
from apps.common.api import fail
from apps.common.messages import language_of, required, say
from apps.common.storefront import ascii_int, language_id, positive_int, value

from . import follow_selectors as reads
from . import follow_services as service


class _Follow(APIView):
    policy = AUTHENTICATED
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "storefront"

    def language(self, request) -> str:
        return language_of(value(request, "language_code", "en"))

    def store_id(self, request) -> tuple[int | None, str | None]:
        """(store id, error message) of the `store_id` field."""
        language = self.language(request)
        raw = value(request, "store_id")
        if raw in (None, ""):
            return None, required("store id", language)
        number = ascii_int(raw)
        if number is None:
            return None, say("The store id must be an integer.", language)
        return number, None

    def state(self, request, store_id: int, *, following: bool, message: str | None, count: int) -> Response:
        body = {"status": True, "data": {"store_id": store_id, "is_following": following, "followers_count": count}}
        if message:
            body["message"] = say(message, self.language(request))
        return Response({**body, "code": 200})


class StoreFollowView(_Follow):
    """POST store/follow {store_id}"""

    def post(self, request):
        store_id, problem = self.store_id(request)
        if problem:
            return fail(problem)
        try:
            count = service.follow(request.user, store_id)
        except service.FollowError as error:
            return fail(say(str(error), self.language(request)))
        return self.state(request, store_id, following=True, message="Store followed successfully", count=count)


class StoreUnfollowView(_Follow):
    """POST store/unfollow {store_id}"""

    def post(self, request):
        store_id, problem = self.store_id(request)
        if problem:
            return fail(problem)
        count = service.unfollow(request.user, store_id)
        return self.state(request, store_id, following=False, message="Store unfollowed successfully", count=count)


class StoreFollowStatusView(_Follow):
    """GET store/follow-status?store_id="""

    def get(self, request):
        store_id, problem = self.store_id(request)
        if problem:
            return fail(problem)
        return self.state(
            request,
            store_id,
            following=reads.is_following(request.user, store_id),
            message=None,
            count=reads.follower_count(store_id),
        )


class FollowedStoresView(_Follow):
    """GET user/followed-stores?limit=&page="""

    def get(self, request):
        per_page = positive_int(value(request, "limit"), 10, 100)
        page = positive_int(value(request, "page"), 1, 100_000)
        rows, total = reads.followed_stores(
            request.user, language_id=language_id(request), per_page=per_page, offset=(page - 1) * per_page
        )
        return Response(
            {
                "status": True,
                "data": rows,
                "paginate": {"total_records": total, "current_page_records": len(rows)},
                "code": 200,
            }
        )
