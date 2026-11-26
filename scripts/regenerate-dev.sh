#!/usr/bin/env bash
# DEVELOPMENT ONLY, before the first deployment: regenerate the models from tools/legacy_schema, rebuild the
# initial migrations and recreate the (empty) development database. It deletes the migration files and all
# tables owned by the app user, so never run it against a database that holds data you want to keep.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
"$PY" tools/legacy_schema/generate_models.py
.venv/bin/ruff check apps --fix -q || true
.venv/bin/ruff format apps -q
find apps -path "*/migrations/0*.py" -delete
./scripts/pg.sh status >/dev/null 2>&1 || ./scripts/pg.sh start >/dev/null
./scripts/pg.sh psql -q -c "DROP OWNED BY theia_app CASCADE;"
APPS=$(grep -oE '"apps\.[a-z_]+"' config/settings/base.py | tr -d '"' | sed 's/apps\.//' | grep -v common | tr '\n' ' ')
"$PY" manage.py makemigrations $APPS | grep -E "Migrations for|Error" || true
"$PY" manage.py migrate -v 0
echo "done: models, migrations and the development database are rebuilt (empty)."
