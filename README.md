# Theia Backend (Django)

Replaces `Theia-Backend-Laravel` for the admin. Plan: `../docs/backend/BACKEND-PLAN.md`. Checklist: `../DJANGO_BACKEND_CHECKLIST.md`. Legacy cleanup policy: `../docs/backend/LEGACY-CLEANUP.md`.

## Database (PostgreSQL)

The project has its own PostgreSQL 14, separate from any system one. It lives in `~/theia-pgdata`, listens only on `127.0.0.1:5440`, and does not start by itself after a reboot.

```bash
scripts/pg-init.sh        # ONE TIME: creates the cluster, role `theia_app`, database `theia`, writes .env
scripts/pg.sh start       # start it (also after every reboot)
scripts/pg.sh status
scripts/pg.sh stop
scripts/pg.sh psql        # open a SQL prompt as the app user
```

- Passwords are generated and never printed. The admin login is in `~/.theia-pg-admin` (mode 600), the app login in `.env` (git-ignored). Neither goes in code or docs.
- `DATABASE_URL` is required, with no fallback. Tests also run on PostgreSQL in a throwaway `test_theia` database, so real data is never touched.
- The Laravel MySQL data (database `pantheia`) is only a **source** for the data migration (task B3b).

## Legacy data (MySQL to PostgreSQL)

```bash
LEGACY_MYSQL_URL=mysql://user:password@127.0.0.1:3306/pantheia .venv/bin/python manage.py import_legacy --dry-run
LEGACY_MYSQL_URL=...                                           .venv/bin/python manage.py import_legacy --wipe
scripts/regenerate-dev.sh   # DEV ONLY: regenerate models + migrations, recreate the empty database
```

The models are generated from the legacy schema (`tools/legacy_schema/`, edit `registry.py`, not `models.py`). Details: `../docs/backend/schema/`.

## Setup

```bash
python3 -m venv .venv            # on Debian/Ubuntu without python3-venv: use `virtualenv .venv`
.venv/bin/pip install -r requirements/dev.txt
cp .env.example .env
.venv/bin/python manage.py runserver 127.0.0.1:8765
```

Port 8100 is used by another project on the dev machine, so use a different one.
Always install through `.venv/bin/pip`. Plain `pip` installs into your user-level Python.

## Checks

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

API docs (dev only): `/api/docs`. Schema: `/api/schema`.

## Conventions

- URLs match Laravel exactly: `/api/v1/...`, **no trailing slash**.
- Endpoints are **private by default** (`IsAuthenticated`). A public endpoint must say `AllowAny` explicitly.
- Never return exception text to the client. Log it, return a generic message.
- CORS is off until `CORS_ALLOWED_ORIGINS` lists the browser app's origin (`django-cors-headers`; Bearer token, no cookies, so no credentials).
- Responses keep the Laravel envelope (`status`, `message`, `code`, ...).
- Per app: `models`, `selectors` (reads), `services` (writes and business rules), `serializers`, thin `views`, `urls`, `tests`.
- Settings: `dev` has a throwaway key, `test` is fixed, `prod` has no defaults and refuses to start without `SECRET_KEY` and `ALLOWED_HOSTS`.

