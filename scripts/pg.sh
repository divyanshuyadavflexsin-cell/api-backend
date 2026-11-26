#!/usr/bin/env bash
# Start, stop or inspect the project's own PostgreSQL (separate from the system one on port 5432).
# Usage: scripts/pg.sh start|stop|status|psql
set -euo pipefail
PGBIN=/usr/lib/postgresql/14/bin
PGDATA="${THEIA_PGDATA:-$HOME/theia-pgdata}"
PGPORT="${THEIA_PGPORT:-5440}"

case "${1:-}" in
  start)  "$PGBIN/pg_ctl" -D "$PGDATA" -l "$PGDATA/server.log" -o "-p $PGPORT" -w start ;;
  stop)   "$PGBIN/pg_ctl" -D "$PGDATA" -m fast stop ;;
  status) "$PGBIN/pg_ctl" -D "$PGDATA" status ;;
  psql)   shift; set -a; . "$(dirname "$0")/../.env"; set +a
          "$PGBIN/psql" "${DATABASE_URL}" "$@" ;;
  *) echo "usage: $0 start|stop|status|psql" >&2; exit 2 ;;
esac
