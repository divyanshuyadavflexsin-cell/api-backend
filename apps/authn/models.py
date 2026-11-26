from django.conf import settings
from django.db import models


class AccessToken(models.Model):
    """A login token that has been issued. Replaces Passport's `oauth_access_tokens`.

    The token itself is a signed JWT. This row exists so that logging out (or an admin revoking access) really
    ends the session: a JWT alone cannot be taken back before it expires.
    """

    jti = models.CharField(max_length=36, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="access_tokens")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "access_tokens"
        indexes = [models.Index(fields=["user", "revoked_at"])]
