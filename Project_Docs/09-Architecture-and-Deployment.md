# 09. Project Architecture and Deployment

| | |
|---|---|
| **Document** | System Architecture, Security Design, API Surface and Deployment |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Architecture at a glance

| Aspect | Legacy system | New system |
|---|---|---|
| API | Laravel 5.8 (PHP 7.1), Passport tokens | Django 5.2 with Django REST framework, signed tokens kept in the database |
| Admin and vendor panel | Angular 9 single-page app | Next.js 16 (React 19, TypeScript) |
| Customer storefront | Angular 9 with server-side rendering | Next.js (nearly complete); Angular remains a fallback until release |
| Database | MySQL | PostgreSQL |
| Files | Cloud object storage, browser-side upload | Server disk, upload through the API |
| Search | External search service called from the browser | Application database search |
| Chat | Polling over REST | REST plus WebSocket (Redis channel layer) |
| Scheduled work | Laravel scheduler plus public web routes | Cron commands, one per job |
| API contract | `/api/v1/...`, no trailing slash, envelope with `status`, `message`, `code` | Same |

## 2. System context

```mermaid
flowchart TB
    subgraph Users
        CU[Customer browser or mobile app]
        VA[Vendor, staff, admin browser]
    end
    subgraph Frontends
        SF[Storefront: Next.js, Angular as fallback]
        AD[Admin and vendor panel: Next.js]
    end
    subgraph Edge
        RP[Reverse proxy: HTTPS, static and uploaded files]
    end
    subgraph Backend
        API[Django REST API: Gunicorn]
        WS[Chat WebSocket: ASGI server]
        CR[Cron jobs: manage.py commands]
    end
    subgraph Data
        PG[(PostgreSQL)]
        RD[(Redis)]
        FS[(Upload folder on server disk)]
    end
    subgraph External
        ST[Stripe]
        SM[SMTP mail server]
        TW[SMS provider: optional]
    end
    CU --> SF
    VA --> AD
    SF --> RP
    AD -->|server-side proxy /api/backend| RP
    RP --> API
    RP --> WS
    RP --> FS
    API --> PG
    API --> ST
    API --> SM
    API --> TW
    API --> RD
    WS --> RD
    WS --> PG
    CR --> PG
    CR --> SM
    CR --> ST
```

## 3. Code architecture (Django API)

```mermaid
flowchart LR
    R[HTTP request] --> MW[Middleware: CORS, policy gate]
    MW --> VW[View: thin, validates input]
    VW --> PM[Permission class: policy for this endpoint]
    VW --> SV[Service: writes and business rules, in a transaction]
    VW --> SL[Selector: reads and scoping]
    SV --> MD[Models]
    SL --> MD
    MD --> DB[(PostgreSQL)]
    SV --> GW[Gateways: Stripe, SMS, mail]
```

| Layer | File pattern | Rule |
|---|---|---|
| Models | `models.py` | Generated from the legacy schema; edit `tools/legacy_schema/registry.py`, not the file |
| Selectors | `*_selectors.py` | Read-only queries, always scoped to what the caller may see |
| Services | `*_services.py` | All writes and business rules; transactional; re-check access |
| Serializers and input | `*_input.py`, serializers | Validate and clean every input |
| Views | `*_views.py` | Thin: declare the policy, call a service or selector, return the envelope |
| URLs | `urls.py` | One list per app, all under `/api/v1/` |
| Scopes | `*_scopes.py` | Which vendors, stores, staff or customers a user may reach |
| Tests | `tests/` | Behaviour tests and access tests per module |

**Apps (17):** `common`, `authn`, `uploads`, `accounts`, `vendors`, `locations`, `catalog`, `orders`, `payments`,
`subscriptions`, `shopping`, `promotions`, `cms`, `dashboard`, `mailing`, `chat`, `notifications`, plus `configuration`
(settings tables only).

## 4. Admin panel architecture (Next.js)

| Part | Design |
|---|---|
| Layout | `src/app` pages in two groups: `(auth)` (login, forgot and reset password) and `(admin)` (about 20 areas) |
| Features | `src/features/<area>`: API calls, types, pages and tests together |
| Shared code | `src/shared` (forms, lists, charts, upload, maps, notifications) and `src/core` (API client, auth, i18n, theme) |
| Server state and forms | TanStack Query, react-hook-form with zod |
| Languages | English and Spanish (next-intl) |
| Browser to API | The browser never calls Django directly. It calls the Next.js route `/api/backend/[...path]`, which forwards to `BACKEND_API_URL` |
| Session | The access token is kept in an httpOnly cookie set by the Next.js server and never exposed to page scripts |
| Route guard | `src/proxy.ts` redirects legacy URLs, checks the cookie, asks the API what the role may open and shows a "forbidden" page when it may not. The API still checks every call |

Admin areas: dashboard, categories and category menus, attributes, products, stores, orders, recurring purchases,
payment history and methods, promo codes, CMS, custom mail, reports, role management, staff members, sub-admins and
user management (customers and vendors).

## 5. Security architecture

| Control | Design |
|---|---|
| Private by default | Every endpoint declares a policy (`public`, `authenticated`, `panel`, `admin`, or a module and action permission). A view with no policy is refused |
| Two enforcement points | A middleware turns away anonymous calls to non-public endpoints; a permission class checks the token, the account state and the role |
| Tokens | Signed (HS256) with an id stored in the database; revocable; 7-day default life; revoked at logout and at password reset; a switched-off account's token stops working |
| Passwords | Hashed with bcrypt; legacy hashes accepted |
| One-time codes | Stored only as keyed hashes; 15-minute expiry; five wrong tries burn the code; per-account send limits |
| Data scoping | Selectors and services limit rows to the caller (own vendor, own store, own staff, own customer data) and re-check in the service layer |
| Roles | A role cannot grant permissions its creator does not hold; only the owner or an admin edits a role |
| Rate limits | Named throttles for login, password, storefront reads, search, codes, mail, sign-up, profile, upload, checkout and orders |
| Input handling | Validated input; HTML sanitised; upload size and type checked; image content verified |
| Output handling | No exception text is returned; errors are logged |
| Payments | Prices computed on the server; payment confirmed with the gateway for this customer, amount and basket; one charge per order; refund if saving fails; no card data stored |
| Cross-origin | Explicit allow list; no cookies on the API, so no credentials across origins |
| Production start-up | Refuses to start without a secret key (32 characters or more), allowed hosts and a database; refuses a permission mode other than `enforce` |
| Transport | HTTPS redirect, HSTS for one year with sub-domains, secure cookies, no-sniff header |
| Secrets | Only from environment variables; none in the code or in browser bundles |

Open security items are listed in document 08.

## 6. API surface

| Item | Value |
|---|---|
| Base path | `/api/v1/` |
| Style | REST over JSON; multipart for uploads |
| Declared routes | About 220 across 17 apps |
| Envelope | `status`, `message`, `code`, plus `data` or named keys, as in the legacy API |
| Language | `language_code` query value (`en` or `es`) |
| Marketplace | `country-id` request header |
| Authentication | `Authorization: Bearer <token>` |
| Guest cart | `unique_id` in the request body |
| Documentation | OpenAPI schema at `/api/schema` and Swagger page at `/api/docs`, **development only** |
| Health | `GET /api/v1/health` |
| Storefront inventory | 98 storefront endpoints, all migrated (see `docs/STOREFRONT-API-LIST.csv`) |

Route counts per module are in document 04.

## 7. Configuration

All configuration comes from environment variables (a `.env` file locally). `.env.example` lists every name with a
comment. Values are never committed.

| Group | Variables (names only) |
|---|---|
| Core | `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DATABASE_URL`, `LOG_LEVEL`, `DJANGO_SETTINGS_MODULE` |
| Security | `POLICY_MODE`, `NUM_PROXIES`, `CORS_ALLOWED_ORIGINS`, `CHAT_WS_ALLOWED_ORIGINS`, `SECURE_SSL_REDIRECT`, `ACCESS_TOKEN_DAYS`, `RESET_TOKEN_OPTIONAL`, `GUEST_CART_BY_NUMBER` |
| Cache and chat | `CACHE_URL`, `CHANNEL_REDIS_URL` |
| Payments | `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY` |
| Mail and SMS | `MAIL_*` or `EMAIL_URL`, `DEFAULT_FROM_EMAIL`, `SMS_GATEWAY`, `TWILIO_*` |
| Public addresses | `ADMIN_URL`, `STOREFRONT_URL`, `APP_WEB_URL`, `PUBLIC_FILES_BASE_URL`, `EMAIL_ASSET_BASE_URL`, `HELP_CENTER_URL`, `SUPPORT_EMAIL` |
| Files | `SERVE_UPLOADS` (let Django serve uploads where no web server does) |
| Business | `VENDOR_DEFAULT_ROLE_NAME`, `ONBOARDING_TOKEN_HOURS`, `STOREFRONT_RADIUS_KM`, `RECURRING_MANAGE_URL` |
| Legacy import | `LEGACY_MYSQL_URL` (one-off use only) |
| Next.js admin | `BACKEND_API_URL`, `SESSION_COOKIE_PREFIX`, `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` |

**Settings files:** `config/settings/dev.py` (development), `test.py` (tests) and `prod.py` (production, no defaults).

## 8. Deployment architecture

```mermaid
flowchart TB
    INT((Internet)) --> LB[Reverse proxy with TLS certificate]
    LB -->|/api/v1 HTTP| GU[Gunicorn workers: Django API]
    LB -->|/ws/chat/| DA[ASGI server: WebSocket]
    LB -->|admin site| NX[Next.js server]
    LB -->|/images, /storage| UP[(Uploads folder)]
    NX -->|BACKEND_API_URL| GU
    GU --> PGS[(PostgreSQL)]
    DA --> PGS
    GU --> RDS[(Redis: cache and chat)]
    DA --> RDS
    CRON[cron on API host] --> PGS
```

**Components to deploy**

| Component | Notes |
|---|---|
| Django API | Gunicorn with `config.settings.prod`; several workers need a shared cache |
| Chat WebSocket | ASGI entry point `config/asgi.py`; needs Redis (`CHANNEL_REDIS_URL`); if the chat packages are absent the API still runs and chat falls back to polling |
| Next.js admin | `npm run build` then `npm run start` behind the proxy |
| PostgreSQL | Dedicated database and role for the application |
| Redis | Chat channel layer and the shared cache |
| Uploads | Folder `media/images` on the API host (default location), served by the proxy through `/images/` and `/storage/...` aliases. Back it up with the database |
| Cron | Install `scripts/crontab.example` as the API user; log to a file such as `/var/log/pantheia/jobs.log` |

**Standard release commands (API host)**

```bash
python -m venv .venv
.venv/bin/pip install -r requirements/lock.txt   # pinned versions; base.txt is the unpinned list
.venv/bin/python manage.py migrate          # DJANGO_SETTINGS_MODULE=config.settings.prod
# restart Gunicorn and the ASGI server
```

**Quality gates before any release**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

Next.js: `npm run check` (type check, lint, tests, build).

## 9. Environments

| Environment | Database | Settings | Notes |
|---|---|---|---|
| Local | Own PostgreSQL cluster started by `scripts/pg.sh`; a different port from any system PostgreSQL | `dev` | API docs enabled; mail printed to the console |
| Test server | Separate database | `prod` with test keys | Shared integration testing |
| UAT | Copy of production data after import | `prod` | Client acceptance |
| Production | Production database | `prod` | Live keys only here |

## 10. Monitoring, logging and operations

| Topic | Approach |
|---|---|
| Logs | To standard output at the level set by `LOG_LEVEL`; the process manager collects them. Job logs go to the cron log file |
| Health | `GET /api/v1/health` for the proxy or an uptime monitor |
| Alerts to set up | Error rate, response time, failed cron jobs (non-zero exit), payment-refund log lines (critical), disk use of the uploads folder, database connections |
| Backups | Database daily plus WAL; uploads folder with the same schedule |
| Capacity | Scale by adding Gunicorn workers behind the proxy; PostgreSQL and Redis are shared |
| Time | The server clock drives the cron times; all stored times are UTC |

## 11. Items to confirm before production

1. Proxy rules for uploaded and private files.
2. Gunicorn worker count and how WebSocket is served.
3. The shared cache address and the proxy count (`NUM_PROXIES`).
4. Allowed browser origins for CORS and for chat.
5. Production Stripe keys, webhook address, SMTP account and SMS choice.
6. Node.js version and hosting method for the Next.js admin.
