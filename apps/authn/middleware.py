from django.http import JsonResponse
from django.urls import Resolver404, resolve

from .policy import policy_of


class PolicyGateMiddleware:
    """First line of defence: an API request that needs an account but carries no credentials is turned away
    before the view runs. (The token itself and the permissions are checked by PolicyPermission, which has the
    authenticated user. A middleware runs earlier and does not.)

    It reads the policy the view declares, so there is no second list of public URLs to keep in sync.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/api/v1/") and not request.headers.get("Authorization"):
            try:
                view = getattr(resolve(request.path).func, "cls", None)
            except Resolver404:
                view = None
            policy = policy_of(view, request.method) if view else None
            if policy is not None and policy.kind != "public":
                return JsonResponse({"message": "Unauthenticated."}, status=401)
        return self.get_response(request)
