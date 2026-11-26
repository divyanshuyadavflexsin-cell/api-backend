#!/usr/bin/env bash
# One-time setup of the project's own PostgreSQL cluster, an app role and the `theia` database.
# Passwords are generated here and never printed: the admin one goes to ~/.theia-pg-admin (mode 600),
# the app one into ../.env (git-ignored).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PGBIN=/usr/lib/postgresql/14/bin
PGDATA="${THEIA_PGDATA:-$HOME/theia-pgdata}"
PGPORT="${THEIA_PGPORT:-5440}"
ADMIN_FILE="$HOME/.theia-pg-admin"

[ -e "$PGDATA" ] && { echo "$PGDATA already exists. Nothing done." >&2; exit 1; }
ADMIN_PW=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
APP_PW=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)

PWFILE=$(mktemp); chmod 600 "$PWFILE"; printf '%s' "$ADMIN_PW" > "$PWFILE"
"$PGBIN/initdb" -D "$PGDATA" -U theia_admin --pwfile="$PWFILE" \
  --auth-local=scram-sha-256 --auth-host=scram-sha-256 --encoding=UTF8 --locale=en_US.utf8 >/dev/null
rm -f "$PWFILE"

# Listen on localhost only; the socket lives inside the data directory (no /var/run permissions needed).
cat >> "$PGDATA/postgresql.conf" <<EOC
listen_addresses = '127.0.0.1'
port = $PGPORT
unix_socket_directories = '$PGDATA'
EOC

printf 'host=127.0.0.1 port=%s user=theia_admin password=%s\n' "$PGPORT" "$ADMIN_PW" > "$ADMIN_FILE"; chmod 600 "$ADMIN_FILE"
"$HERE/pg.sh" start >/dev/null

export PGPASSWORD="$ADMIN_PW"
PSQL=("$PGBIN/psql" -h 127.0.0.1 -p "$PGPORT" -U theia_admin -d postgres -v ON_ERROR_STOP=1 -q)
"${PSQL[@]}" -c "CREATE ROLE theia_app LOGIN PASSWORD '$APP_PW' CREATEDB;"   # CREATEDB: Django tests create a test database
"${PSQL[@]}" -c "CREATE DATABASE theia OWNER theia_app ENCODING 'UTF8' LC_COLLATE 'en_US.utf8' LC_CTYPE 'en_US.utf8' TEMPLATE template0;"

ENVF="$HERE/../.env"
[ -e "$ENVF" ] || cp "$HERE/../.env.example" "$ENVF"
python3 - "$ENVF" "$APP_PW" "$PGPORT" <<'EOP'
import re, sys
path, pw, port = sys.argv[1:]
s = open(path).read()
line = f"DATABASE_URL=postgres://theia_app:{pw}@127.0.0.1:{port}/theia"
s = re.sub(r"^#?\s*DATABASE_URL=.*$", line, s, flags=re.M) if re.search(r"^#?\s*DATABASE_URL=", s, re.M) else s + "\n" + line + "\n"
open(path, "w").write(s)
EOP
chmod 600 "$ENVF"
echo "done: cluster at $PGDATA (port $PGPORT), database 'theia', role 'theia_app'."
echo "admin login saved in $ADMIN_FILE, app login in $ENVF (neither is printed)."
