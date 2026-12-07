"""Every endpoint, every method, every kind of caller: nobody gets in who should not.

The rule of the panel is that the server decides (the menu only hides links). This test does not trust that each
view declared the right thing: it calls EVERY endpoint with each kind of caller who must be refused and checks the
answer is a refusal. A new endpoint is covered the day it is added, with no list to keep up.

Refused callers: no token; a revoked token; a customer (even with a role that ticks everything); a panel user with no
role; a panel user whose role ticks everything EXCEPT what this endpoint needs; a staff member who is switched off."""

import re

import pytest
from django.core.cache import cache
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.models import AccessToken
from apps.authn.policy import policy_of
from apps.authn.tests.test_policy import client_for, role_json, user_with, world  # noqa: F401

pytestmark = pytest.mark.django_db
HTTP = {"GET": "get", "POST": "post", "PUT": "put", "PATCH": "patch", "DELETE": "delete"}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


def _routes(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _routes(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern) and prefix.startswith("api/v1/"):
            yield prefix + str(p.pattern), getattr(p.callback, "cls", None)


def _url(route: str) -> str:
    return "/" + re.sub(r"<(\w+):\w+>", lambda m: "1" if m.group(1) == "int" else "x", route)


def endpoints():
    """(url, method, policy) for every method every API view answers."""
    found = []
    for route, view in _routes(get_resolver().url_patterns):
        for method in HTTP:
            if view is not None and hasattr(view, method.lower()):
                policy = policy_of(view, method)
                assert policy is not None, f"{method} {route} declares no policy"
                found.append((_url(route), method, policy))
    return found


def _call(client: APIClient, method: str, url: str):
    kwargs = {} if method == "GET" else {"data": {}, "format": "json"}
    return getattr(client, HTTP[method])(url, **kwargs)


def _everything_except(policy, all_pairs) -> str:
    """A role that ticks every action of every module, but not the ones this endpoint accepts."""
    blocked = set(policy.any_of)
    modules: dict[str, list[str]] = {}
    for module, action in sorted(all_pairs - blocked):
        modules.setdefault(module, []).append(action)
    return role_json(**modules)


def test_nobody_gets_in_who_should_not(world):  # noqa: F811
    routes = endpoints()
    assert len(routes) > 100  # the scan really found the API
    all_pairs = {pair for _u, _m, policy in routes for pair in policy.any_of}

    everything = role_json(**{m: sorted({a for mm, a in all_pairs if mm == m}) for m, _a in all_pairs})
    customer = user_with(everything, user_type="user", email="shopper@example.com")
    norole = user_with(None, user_type="staff", email="norole@example.com")
    off = user_with(everything, user_type="staff", email="off@example.com")
    User.objects.filter(pk=off.pk).update(status=0)
    switched_off = off
    revoked_user = user_with(everything, user_type="vendor", email="revoked@example.com")
    everyone_else = user_with(everything, user_type="vendor", email="allperms@example.com")
    norole_staff_all = client_for(user_with(everything, user_type="sub_admin", email="subadmin@example.com"))
    revoked = client_for(revoked_user)
    AccessToken.objects.filter(user=revoked_user).update(revoked_at="2020-01-01T00:00:00Z")
    anonymous = APIClient()
    # A fresh token for each call: signing out (the logout endpoint) would otherwise end the token for the calls after it.
    fresh = client_for

    leaks = []
    for url, method, policy in routes:
        if policy.kind == "public":
            continue
        callers = {
            "no token": (anonymous, {401}),
            "revoked token": (revoked, {401}),
            "switched off": (switched_off, {401, 403}),
        }
        if policy.kind in ("panel", "permission", "admin"):
            callers["customer"] = (customer, {403})
        if policy.kind == "admin":
            # a vendor or staff member holding every permission of every module is still not the admin
            callers["vendor with every permission"] = (client_for(everyone_else), {403})
            callers["staff with every permission"] = (norole_staff_all, {403})
        if policy.kind == "permission":
            callers["panel user, no role"] = (norole, {403})
            partial = user_with(
                _everything_except(policy, all_pairs), email=f"p{len(leaks)}{abs(hash(url + method))}@example.com"
            )
            callers["role without this permission"] = (partial, {403})
        for name, (client, allowed) in callers.items():
            who = client if isinstance(client, APIClient) else fresh(client)
            status = _call(who, method, url).status_code
            if status not in allowed:
                leaks.append(f"{method} {url} as {name}: {status} (wanted {sorted(allowed)}) [{policy}]")
    assert not leaks, "\n" + "\n".join(leaks)
