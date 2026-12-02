"""A one-time ticket to open the live chat socket.

The admin keeps the access token in an httpOnly cookie that the browser JavaScript cannot read, so the page cannot send
it over a WebSocket. Instead it asks the API (through the proxy, which attaches the token) for a ticket: a random value,
good for 30 seconds and for one use, that names the signed-in person and the token they signed in with. The socket
redeems it as its first message. A ticket in a web address would end up in logs; this never does.
"""

import secrets
from datetime import datetime, timezone

from django.core.cache import cache

from apps.authn.authentication import account_is_active
from apps.authn.models import AccessToken

from .rules import chat_allowed

TICKET_SECONDS = 30
_PREFIX = "chat-ws-ticket:"


def issue_ticket(token: AccessToken) -> str:
    ticket = secrets.token_urlsafe(32)
    cache.set(_PREFIX + ticket, token.jti, TICKET_SECONDS)
    return ticket


def _live_token(jti: str) -> AccessToken | None:
    stored = AccessToken.objects.select_related("user").filter(jti=jti, revoked_at__isnull=True).first()
    if stored is None or stored.expires_at <= datetime.now(timezone.utc):
        return None
    user = stored.user
    if user.is_deleted or not account_is_active(user) or not chat_allowed(user):
        return None
    return stored


def redeem_ticket(ticket) -> AccessToken | None:
    """The token the ticket was issued for, or None (unknown, used, expired, or the person may no longer chat)."""
    if not isinstance(ticket, str) or not 20 <= len(ticket) <= 100:
        return None
    jti = cache.get(_PREFIX + ticket)
    if jti is None or not cache.delete(_PREFIX + ticket):  # whoever deletes it first wins: one use only
        return None
    return _live_token(jti)


def still_valid(jti: str) -> bool:
    """Is the session behind an open socket still allowed (not signed out, not switched off)?"""
    return _live_token(jti) is not None
