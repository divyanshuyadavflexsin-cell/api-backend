"""`python manage.py tidy_chat [--apply]`: merge split conversations and delete the empty ones (see apps/chat/tidy.py).

Without `--apply` it only reports what it would do. Take a database backup before using `--apply` on real data."""

from django.core.management.base import BaseCommand

from apps.chat.tidy import tidy


class Command(BaseCommand):
    help = "Merges the split conversations of each pair of people and deletes empty ones (report only without --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="really change the database (default: report only)")

    def handle(self, *args, **options):
        report = tidy(apply=options["apply"])
        verb = "Done" if options["apply"] else "Would do (nothing changed, add --apply)"
        self.stdout.write(
            f"{verb}: {report.pairs_merged} pair(s) merged ({report.conversations_removed_by_merge} conversation(s) "
            f"folded in, {report.messages_moved} message(s) moved); {report.empty_deleted} empty one(s) deleted."
        )
