from .base import *  # noqa: F403

DEBUG = False
# No defaults here on purpose: production fails at startup if these are missing.
SECRET_KEY = env("SECRET_KEY")  # noqa: F405
if len(SECRET_KEY) < 32:  # it also signs the login tokens
    raise ImportError("SECRET_KEY must be at least 32 characters")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")  # noqa: F405
# Permissions are always enforced in production. "audit" (log but let through) is for a rollout on a test copy only.
if POLICY_MODE != "enforce":  # noqa: F405
    raise ImportError('POLICY_MODE must be "enforce" in production')

SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)  # noqa: F405
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
