import json
import os
from datetime import datetime, timezone
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import connection, transaction

from apps.common.legacy_import.report import render_markdown
from apps.common.legacy_import.runner import Importer
from apps.common.legacy_import.sources import MySQLSource
from apps.common.legacy_import.spec import load_spec


class Command(BaseCommand):
    help = (
        "Copies the legacy MySQL data into PostgreSQL (task B3b). Reads LEGACY_MYSQL_URL. Never writes to MySQL. "
        "Everything runs in one transaction: it is all or nothing."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--wipe", action="store_true", help="empty the target tables first (needed if they hold data)"
        )
        parser.add_argument("--dry-run", action="store_true", help="do everything and check it, then roll back")
        parser.add_argument(
            "--report", default=str(Path(settings.BASE_DIR).parent / "docs/backend/schema/IMPORT-REPORT.md")
        )

    def handle(self, *args, wipe, dry_run, report, **options):
        # A re-run with --wipe deletes the target tables. That is fine for development and rehearsals, and
        # catastrophic once Django holds real data, so it is refused unless clearly allowed.
        if not (settings.DEBUG or os.environ.get("ALLOW_LEGACY_IMPORT") == "1"):
            raise CommandError("Refusing to run outside development. Set ALLOW_LEGACY_IMPORT=1 if this is intended.")
        if "LEGACY_MYSQL_URL" not in os.environ:
            raise CommandError("Set LEGACY_MYSQL_URL=mysql://user:password@host:port/database")

        spec = load_spec()
        source = MySQLSource()
        try:
            with transaction.atomic():
                self._prepare_target(spec, wipe)
                result = Importer(source, spec).run()
                self.stdout.write(render_markdown(result, dry_run=dry_run))
                if dry_run or not result.ok:
                    transaction.set_rollback(True)
        finally:
            source.close()

        Path(report).write_text(render_markdown(result, dry_run=dry_run))
        self._write_detail_log(result)
        if not result.ok:
            raise CommandError("The import failed its checks and was rolled back. See the report.")
        self.stdout.write(self.style.SUCCESS("Dry run finished, nothing was kept." if dry_run else "Import committed."))

    def _prepare_target(self, spec, wipe: bool) -> None:
        domain = [m for m in apps.get_models() if m._meta.db_table in spec.registry.APP_OF]
        domain += [apps.get_model("vendors", "StoreStaff"), apps.get_model("catalog", "CategoryAttribute")]
        if any(m.objects.exists() for m in domain):
            if not wipe:
                raise CommandError("The target tables already hold data. Re-run with --wipe to replace it.")
            tables = [m._meta.db_table for m in domain]
            with connection.cursor() as cur:
                for statement in connection.ops.sql_flush(no_style(), tables, reset_sequences=True, allow_cascade=True):
                    cur.execute(statement)

    def _write_detail_log(self, result) -> None:
        """Ids of dropped rows, for the people checking the import. Kept out of the repository (see .gitignore)."""
        logs = Path(settings.BASE_DIR) / "logs"
        logs.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        detail = {
            t: {"dropped_ids": r.dropped_ids, "nulled": r.nulled, "unparsed": r.unparsed}
            for t, r in result.tables.items()
            if r.dropped_ids or r.nulled or r.unparsed
        }
        (logs / f"legacy-import-{stamp}.json").write_text(json.dumps(detail, indent=1, default=str))
