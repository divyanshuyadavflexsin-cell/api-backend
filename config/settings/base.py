"""Settings shared by every environment. Anything secret or environment-specific comes from env vars."""

import importlib.util
from pathlib import Path

import environ
from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(env_file)

DEBUG = env.bool("DEBUG", default=False)
# SECRET_KEY is set per environment (dev default, test fixed, prod required from the environment).
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    *(["daphne"] if importlib.util.find_spec("daphne") else []),  # makes `runserver` speak WebSocket too
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "corsheaders",
    "drf_spectacular",
    "apps.common",
    "apps.authn",
    "apps.uploads",
    # Domain apps. Their models are generated from the legacy database: see tools/legacy_schema/.
    "apps.accounts",
    "apps.vendors",
    "apps.locations",
    "apps.catalog",
    "apps.orders",
    "apps.payments",
    "apps.subscriptions",
    "apps.shopping",
    "apps.promotions",
    "apps.cms",
    "apps.dashboard",
    "apps.mailing",
    "apps.chat",
    "apps.notifications",
    "apps.configuration",
]

# enforce: deny what a user's role does not allow. audit: let it through but log "WOULD DENY" (rollout only).
POLICY_MODE = env("POLICY_MODE", default="enforce")

# A 10 MB picture is about 13.4 MB as base64 text. Django's default (2.5 MB) would refuse it with an error page.
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024 * 1024

# Access tokens last this long (Laravel: 1 year by default, 1 week with remember_me).
ACCESS_TOKEN_DAYS = env.int("ACCESS_TOKEN_DAYS", default=7)
# Public base URL of uploaded files, used to build image links in API responses.
# Files uploaded through the API (task B7). Served by the web server in production, by Django in development.
UPLOAD_ROOT = BASE_DIR / "media" / "images"
# Let Django serve /images/ and /storage/ itself. Off by default: production should use a web server alias.
SERVE_UPLOADS = env.bool("SERVE_UPLOADS", default=False)
UPLOAD_DIR_NAME = "uploads"
# A vendor applicant has no login yet: the sign-up token that proves "this is my application" lives this long.
ONBOARDING_TOKEN_HOURS = env.int("ONBOARDING_TOKEN_HOURS", default=72)
# Mail. Either EMAIL_URL (smtp://user:pass@host:587), or the MAIL_* names the Laravel .env used (MAIL_HOST, MAIL_PORT,
# MAIL_USERNAME, MAIL_PASSWORD, MAIL_ENCRYPTION), so an existing .env keeps working. With neither, development prints
# the emails in the console.
if env("EMAIL_URL", default=""):
    vars().update(env.email_url("EMAIL_URL"))
elif env("MAIL_HOST", default=""):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = env("MAIL_HOST")
    EMAIL_PORT = env.int("MAIL_PORT", default=587)
    EMAIL_HOST_USER = env("MAIL_USERNAME", default="")
    EMAIL_HOST_PASSWORD = env("MAIL_PASSWORD", default="")
    _encryption = env("MAIL_ENCRYPTION", default="tls").strip().lower()
    EMAIL_USE_SSL = _encryption == "ssl"
    EMAIL_USE_TLS = _encryption in ("tls", "starttls")
    EMAIL_TIMEOUT = 20  # a mail server that does not answer must not hold a request for ever
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
_mail_from = env("MAIL_EMAIL_ADDRESS", default="")
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL", default=f"Pantheia <{_mail_from}>" if _mail_from else "Pantheia <no-reply@pantheia.com>"
)
# Where the admin panel is, for the links in the mails it sends (a new staff member is sent to set a password there)
ADMIN_URL = env("ADMIN_URL", default="http://localhost:3000")
# The customer site: a vendor asked for more information is sent to its sign up page to correct the application
STOREFRONT_URL = env("STOREFRONT_URL", default="http://localhost:3001")
# The look of the mails: pictures are fetched by the reader's mail program, so this must be an address anyone can open
# (the logo and the social icons the old system served from its public/images folder).
# The Amazon S3 bucket of the old system. The API does not store anything in it (uploads go to the server's disk, see
# apps/uploads/storage.py); these are read only by `manage.py check_s3`, which tells whether the keys and bucket work.
AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID", default="")
AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY", default="")
AWS_DEFAULT_REGION = env("AWS_DEFAULT_REGION", default="")
AWS_BUCKET = env("AWS_BUCKET", default="")
AWS_URL = env("AWS_URL", default="")
EMAIL_ASSET_BASE_URL = env("EMAIL_ASSET_BASE_URL", default="https://api.pantheia.com/public/images")
HELP_CENTER_URL = env("HELP_CENTER_URL", default="https://pantheia.com/help-center")
SUPPORT_EMAIL = env("SUPPORT_EMAIL", default="support@pantheia.com")
# The role a vendor gets when it is approved and has none. Laravel set role 137 ("Vendors Role") on EVERY status change,
# which also wiped a role an admin had given the vendor; now only an approved vendor with no role gets it.
VENDOR_DEFAULT_ROLE_NAME = env("VENDOR_DEFAULT_ROLE_NAME", default="Vendor Administrator")

# Cards are kept by Stripe. Laravel read the secret key from the `general_settings` table; here it is an environment
# variable like every other secret. Without it the card endpoints answer "payments are not set up".
# The Laravel names (STRIPE_SECRET, STRIPE_KEY) are read too, so an existing .env keeps working.
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default=env("STRIPE_SECRET", default=""))
# The publishable key is public by design (the browser needs it); the admin gets it from the setup answer, so the
# Next.js app does not need its own copy.
STRIPE_PUBLISHABLE_KEY = env("STRIPE_PUBLISHABLE_KEY", default=env("STRIPE_KEY", default=""))
PAYMENT_GATEWAY = "apps.payments.payment_gateway.StripeGateway"
PUBLIC_FILES_BASE_URL = env("PUBLIC_FILES_BASE_URL", default="http://localhost:8000")

# One table for every kind of user (admin, vendor, staff, sub-admin, customer), as in the legacy database.
AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Before CommonMiddleware and the policy gate: it answers the browser's preflight (OPTIONS) itself and adds the
    # CORS headers to every later answer, the gate's 401 included.
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.authn.middleware.PolicyGateMiddleware",
]

# CORS: which browser apps (other origins) may call the API. EMPTY by default = no cross-origin access. List the exact
# origins (scheme + host + port, no path, no trailing slash) in .env, for example:
# CORS_ALLOWED_ORIGINS=http://localhost:4200,https://pantheia.com
# The API uses a Bearer token in a header, never a cookie, so credentials are not allowed across origins.
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = False
CORS_URLS_REGEX = r"^/api/v1/.*$"
CORS_ALLOW_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
# The browser may send these next to the standard ones: the sign-up credential, the "correct your application" link, the
# marketplace the page is showing (read by `country_id`).
CORS_ALLOW_HEADERS = (*default_headers, "country-id", "x-onboarding-token", "x-profile-edit-token")

# Only needed to render the API docs page (drf-spectacular's Swagger UI template).
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Live chat (WebSocket). The channel layer carries events between workers: Redis in production (CHANNEL_REDIS_URL), or
# memory for one development process. Origins allowed to open the socket: the admin address, e.g. https://admin.pantheia.com.
# Closed unless listed: with no list, only development (DEBUG) allows any origin, so a forgotten setting never opens it.
CHAT_WS_ALLOWED_ORIGINS = env.list("CHAT_WS_ALLOWED_ORIGINS", default=["*"] if DEBUG else [])
_channel_redis = env("CHANNEL_REDIS_URL", default="")
CHANNEL_LAYERS = {
    # protocol 2: an older Redis server (before 6) refuses the newer protocol ("unknown command HELLO")
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        # socket_timeout: the channel layer waits up to 5 s for news; the library's own 5 s default would cut that wait
        "CONFIG": {"hosts": [{"address": _channel_redis, "protocol": 2, "socket_timeout": 20}]},
    }
    if _channel_redis
    else {"BACKEND": "channels.layers.InMemoryChannelLayer"}
}

# The Laravel API has no trailing slashes (`login`, `product/list`). Keep URLs identical.
APPEND_SLASH = False

# PostgreSQL only. No default on purpose: a missing DATABASE_URL must fail loudly.
DATABASES = {"default": env.db("DATABASE_URL")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    # Secure by default: an endpoint is private unless it says otherwise.
    "DEFAULT_PERMISSION_CLASSES": ["apps.authn.permissions.PolicyPermission"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.common.api.exception_handler",
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.authn.authentication.BearerTokenAuthentication"],
    "DEFAULT_THROTTLE_RATES": {
        "login": "25/min",
        "password": "25/min",
        # Storefront (task Phase 0). Per client: the signed-in user, else the IP address.
        "storefront": "400/min",  # public catalogue reads (home, category, product page, filters)
        "search": "60/min",  # free-text search is the most expensive public call
        "otp": "10/min",  # sending or checking a one-time code (the codes themselves also burn after 5 wrong tries)
        "mail": "5/min",  # anything that sends an e-mail on behalf of an anonymous caller
        "signup": "30/hour",  # creating accounts
        "profile": "90/hour",  # a signed-in shopper changing profile, address or pickup details
        "upload": "50/hour",  # profile pictures
        # the public, no-login vendor sign-up form (storefront Phase 6): one applicant's browser posts the whole
        # accumulated form again on every step and on "Previous", so it needs far more headroom than a shopper
        # editing their own profile; it is IP-based (nobody is signed in yet), so one slow tester must not starve
        # the next applicant on the same network either. Traced live 2026-12-11: the shared "profile"/"upload"
        # scopes threw a real applicant out mid-form.
        "vendor-onboarding": "400/hour",
        "vendor-upload": "220/hour",  # several required documents, each sometimes redone after a mistake
        "checkout": "900/hour",  # the checkout page, payment preview and promo code of a signed-in shopper
        "order": "30/hour",  # placing an order (a charge): a stolen card cannot be tried hundreds of times
    },
    # How many reverse proxies sit in front of Django. 0 = trust REMOTE_ADDR only. A wrong (too big) number lets a
    # caller choose their own IP with an `X-Forwarded-For` header and walk around every rate limit. Set it in .env.
    "NUM_PROXIES": env.int("NUM_PROXIES", default=0),
}

# Cache: rate limits, code-attempt counters and send caps live here. The default is per process (one counter per
# worker), fine for development only. In production set CACHE_URL=redis://host:6379/1 so workers share them.
CACHES = {"default": env.cache("CACHE_URL", default="locmemcache://")}
if "redis" in CACHES["default"]["BACKEND"]:
    # protocol 2: an older Redis server (before 6) refuses the newer protocol ("unknown command HELLO")
    CACHES["default"]["OPTIONS"] = {"protocol": 2}

# The old Angular "reset password" screen posts only {user_id, password, confirm_password}: it drops the `reset_token`
# that `verify_otp` now returns. True = accept that, relying on "this account's code was verified in the last 15
# minutes" (a person who knows the numeric user id could use that window). False = the token is required (safe; the
# screen must send it). Leave False once the storefront sends the token.
RESET_TOKEN_OPTIONAL = env.bool("RESET_TOKEN_OPTIONAL", default=False)

# Compatibility switch for the OLD Angular cart page: for a guest it calls update-cart-quantity and delete-cart-item
# WITHOUT the guest's unique_id (Laravel found the cart by its number alone, so any visitor could change or delete any
# guest cart). True = accept that again, for guest carts only, by cart number. False = the unique_id is required (safe;
# the page must send it: one field on two calls). Leave False once the storefront sends it.
GUEST_CART_BY_NUMBER = env.bool("GUEST_CART_BY_NUMBER", default=False)

# Text messages (OTP). Console gateway logs only; set the Twilio values in .env and SMS_GATEWAY in production.
SMS_GATEWAY = env("SMS_GATEWAY", default="apps.notifications.sms.ConsoleSmsGateway")
TWILIO_SID = env("TWILIO_SID", default="")
TWILIO_TOKEN = env("TWILIO_TOKEN", default="")
TWILIO_NUMBER = env("TWILIO_NUMBER", default="")

# Public web address of the storefront: share links on the product page are built from it.
APP_WEB_URL = env("APP_WEB_URL", default="https://pantheia.com")
# Where a shopper skips or cancels a recurring order (the link in the reminder mail).
RECURRING_MANAGE_URL = env("RECURRING_MANAGE_URL", default=f"{APP_WEB_URL.rstrip('/')}/order/membership-orders")

# Stores further than this from the shopper are not offered (km). Laravel's constants.radius.value, kept as is.
STOREFRONT_RADIUS_KM = env.int("STOREFRONT_RADIUS_KM", default=50000)

SPECTACULAR_SETTINGS = {
    "TITLE": "Theia API",
    "DESCRIPTION": "Admin API. Replaces the Laravel backend and keeps its response shapes.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
