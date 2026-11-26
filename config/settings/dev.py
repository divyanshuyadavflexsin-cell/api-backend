from .base import *  # noqa: F403

DEBUG = True
SECRET_KEY = env("SECRET_KEY", default="dev-only-not-a-secret-but-long-enough-for-jwt")  # noqa: F405
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
