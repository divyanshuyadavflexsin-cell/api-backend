# 07. Dependency Document

| | |
|---|---|
| **Document** | Dependencies, Release Plan and Rollback Plan |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Software dependencies: Django API

Versions below are those pinned in `requirements/lock.txt` on the date above. `requirements/base.txt` lists the
direct dependencies without pins and `requirements/dev.txt` adds the test and lint tools.

### 1.1 Runtime platform

| Component | Version | Note |
|---|---|---|
| Python | 3.10 or newer | Set in `pyproject.toml` |
| PostgreSQL | 14 or newer | Target database |
| Redis | Any supported release | Needed only for live chat (channel layer). Older servers (before 6) are supported |
| Web server / reverse proxy | nginx or Apache | Terminates HTTPS and serves uploaded files (to be confirmed, document 08) |
| Process manager | Gunicorn (HTTP) and Daphne or another ASGI server (WebSocket) | To be confirmed with DevOps |

### 1.2 Python packages (main)

| Package | Version | Use |
|---|---|---|
| Django | 5.2.19 | Web framework |
| djangorestframework | 3.18.3 | REST API |
| drf-spectacular | 0.30.0 | API schema and docs (development only) |
| django-cors-headers | 4.9.0 | Cross-origin allow list |
| django-environ | 0.14.0 | Settings from environment variables |
| psycopg (binary) | 3.3.9 | PostgreSQL driver |
| PyJWT | 2.15.1 | Signed access tokens |
| bcrypt | 5.0.0 | Password hashes (also verifies legacy hashes) |
| stripe | 12.5.2 | Card gateway |
| channels, channels-redis, daphne | 4.3.2, 4.3.0, 4.2.3 | WebSocket chat |
| Pillow | 12.3.0 | Image validation |
| openpyxl | 3.1.5 | Spreadsheet bulk upload |
| reportlab, segno | 5.1.0, 1.6.6 | Invoice PDF and QR codes |
| nh3 | 0.3.8 | HTML sanitising |
| user-agents | 2.2.0 | Login device information |
| gunicorn | 27.0.1 | Production HTTP server |
| PyMySQL | 1.2.4 | Reads the legacy MySQL database during import |
| boto3 | not pinned | Only for the optional storage check command |

### 1.3 Development and quality tools

| Tool | Version | Use |
|---|---|---|
| pytest, pytest-django | 9.2.0, 4.14.0 | Test suite |
| Ruff | 0.17.6 | Lint, format and security rules |

## 2. Software dependencies: Next.js admin

| Component | Version |
|---|---|
| Next.js | 16.4.5 |
| React | 19.3.0 |
| TypeScript | 5 |
| Tailwind CSS | 4.3 |
| TanStack Query | 5 |
| zustand, react-hook-form, zod | 5, 7, 4 |
| next-intl | 4 (English and Spanish) |
| Radix UI, tiptap, ApexCharts | UI, rich text, charts |
| Stripe JS and React Stripe | 7.10.0, 3.11.0 |
| vitest and Testing Library | Test suite (44 test files) |

Node.js: use a release supported by Next.js 16 (to be fixed in the deployment notes). The legacy Angular apps need Node
14 and are not part of the new system.

## 3. External services

| Service | Purpose | Required in production | Configuration (names only) |
|---|---|---|---|
| Stripe | Cards, payment intents, subscriptions | Yes | `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY` |
| SMTP mail server | Password reset, vendor and staff mails, order mails, e-mailed codes | Yes | `MAIL_HOST`, `MAIL_PORT`, `MAIL_ENCRYPTION`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_EMAIL_ADDRESS` (or `EMAIL_URL`) |
| SMS provider (Twilio) | Phone codes | Optional; without it codes go by e-mail | `SMS_GATEWAY`, `TWILIO_SID`, `TWILIO_TOKEN`, `TWILIO_NUMBER` |
| Redis | Chat channel layer; recommended for the shared cache | Chat: yes. Cache: strongly recommended | `CHANNEL_REDIS_URL`, `CACHE_URL` |
| Firebase Cloud Messaging (HTTP v1) | Phone push | Not yet built | to be defined |
| Object storage (S3) | Legacy file store | No. The API stores uploads on the server disk | `AWS_*` (used only by the check command) |
| Google Maps | Address and store maps in the admin | Yes, for map features | Browser key, restricted by domain |

## 4. Internal and team dependencies

| Dependency | Needed from | For |
|---|---|---|
| Production web-server rules for `/images/` and `/storage/` | DevOps and client | Safe serving of uploaded and private files |
| Worker count and WebSocket serving model | DevOps and client | Cache and chat design |
| Production values for `NUM_PROXIES`, CORS and chat origins | DevOps and client | Rate limits and browser access |
| Business decisions (marketplace restriction, coupon limits, refund on cancel) | Client business owner | Closing audit findings |
| Production Stripe keys and a public webhook address | Client | Payment webhook |
| Legacy MySQL dump and the legacy application key | Client and DevOps | Data load and two-factor secrets |
| Final Next.js storefront build and test pass | Frontend team | UAT and cutover |
| Mobile app update plan | Mobile team (outside these repositories) | New `vendor/...` URL names |

## 5. Dependency order for go-live

```mermaid
flowchart LR
    A[Production config confirmed] --> B[Shared cache and Redis ready]
    B --> C[API deployed on UAT]
    D[Legacy dump and key received] --> E[Data rehearsal]
    C --> E
    E --> F[UAT sign-off]
    G[Open business decisions closed] --> F
    H[Clients updated: storefront and mobile] --> F
    F --> I[Cutover]
```

## 6. Release plan

### 6.1 Branches and environments

| Branch | Environment | Rule |
|---|---|---|
| `Development` | Local and test server | Day-to-day work. Pull before every push |
| `UAT` | Client acceptance | Receives a tested release from `Development` |
| `Production` | Live | Receives only an accepted UAT release |
| `main` | Reference | Kept in line with `Production` after release |

### 6.2 Release checklist

1. All automated tests and lint pass (`pytest`, `ruff check`, `ruff format --check`).
2. Production environment variables are present. The application refuses to start without `SECRET_KEY`, `ALLOWED_HOSTS`
   and `DATABASE_URL`, and refuses to start if `POLICY_MODE` is not `enforce`.
3. Take a database backup.
4. Deploy the code and install packages from `requirements/`.
5. Apply database migrations (`manage.py migrate`).
6. Restart the HTTP and WebSocket processes.
7. Check `GET /api/v1/health`, sign in, place a test order, open chat.
8. Install or confirm the cron entries from `scripts/crontab.example`.
9. Announce the release and record it in the change log.

### 6.3 Cutover plan (legacy to new)

| Step | Action | Owner |
|---|---|---|
| 1 | Announce a maintenance window | Project manager |
| 2 | Put the legacy system in read-only or maintenance mode | DevOps |
| 3 | Take a final MySQL dump and a backup of the legacy files | DevOps |
| 4 | Run the data load into PostgreSQL (`import_legacy`) and verify counts | Backend |
| 5 | Switch the proxy and DNS to the new API and admin | DevOps |
| 6 | Smoke test: sign-in, catalogue, order, payment, chat | QA |
| 7 | Keep the legacy system available but unused for the agreed period | DevOps |
| 8 | Hypercare: watch logs and error rate | Backend |

All users sign in again after cutover because legacy tokens cannot be moved.

## 7. Rollback plan

**Decision point:** rollback is simple while no new orders have been written to PostgreSQL, and harder afterwards,
because data created on the new system does not flow back to MySQL by itself. The go-live checklist therefore has a
formal "no-return" point, set by the project manager after the smoke test.

| Situation | Action |
|---|---|
| Code defect after a normal release | Redeploy the previous tagged release; if a migration was applied, run its reverse migration or restore the pre-release backup |
| Failure during cutover, before the no-return point | Switch the proxy and DNS back to the legacy system (still intact and untouched); fix and retry |
| Failure after the no-return point | Prefer a forward fix. If rollback is unavoidable: stop writes, export orders and payments created since cutover, restore the legacy system, and replay the exported records by a prepared script |
| Data load wrong or incomplete | Re-run `import_legacy --wipe` from the same dump after correcting the rule |
| Payment problem | Disable ordering, review payments in the gateway dashboard, refund where needed |

**Rollback prerequisites (must be ready before cutover)**

- Legacy system and database kept intact and not modified.
- Tested backup of PostgreSQL taken immediately before the load and again before go-live.
- Previous release tagged and deployable.
- Written replay script for orders and payments created after cutover.
- Named decision maker and communication list.
