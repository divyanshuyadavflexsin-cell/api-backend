from .base import *  # noqa: F403

SECRET_KEY = "test-only-not-a-secret-but-long-enough-for-jwt"
DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
# Tests run on PostgreSQL (like production), using DATABASE_URL. Django creates and drops its own
# `test_<name>` database, so the real data is never touched. The role needs CREATEDB.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast, tests only
