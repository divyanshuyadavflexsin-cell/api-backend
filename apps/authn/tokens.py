import uuid
from datetime import datetime, timedelta, timezone

import jwt
from django.conf import settings

from .models import AccessToken

ALGORITHM = "HS256"


def issue_token(user) -> tuple[str, datetime]:
    """A signed access token for `user`, recorded so it can be revoked. Returns (token, expires_at in UTC)."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=settings.ACCESS_TOKEN_DAYS)
    jti = str(uuid.uuid4())
    AccessToken.objects.create(jti=jti, user=user, expires_at=expires_at)
    payload = {"sub": str(user.pk), "jti": jti, "iat": now, "exp": expires_at}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM), expires_at


def read_token(token: str) -> AccessToken | None:
    """The stored token if the JWT is genuine, unexpired and not revoked. Otherwise None (never raises)."""
    try:
        claims = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "jti"]}
        )
    except jwt.PyJWTError:
        return None
    stored = AccessToken.objects.select_related("user").filter(jti=claims["jti"], revoked_at__isnull=True).first()
    if stored is None or str(stored.user_id) != claims["sub"] or stored.expires_at <= datetime.now(timezone.utc):
        return None  # (the stored expiry can be moved earlier to end a session at once)
    return stored
