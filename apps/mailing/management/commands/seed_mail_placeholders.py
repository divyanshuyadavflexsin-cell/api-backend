"""`python manage.py seed_mail_placeholders`: add the mail fields a new database lacks (apps/mailing/placeholders.py).

Without them the "Placeholder Field" select of the mail forms is empty. Run it after the legacy data is imported;
fields that are already there are not touched."""

from django.core.management.base import BaseCommand

from apps.mailing.placeholders import add_defaults


class Command(BaseCommand):
    help = "Adds the default mail placeholders ([first_name], [email], ...) that are missing. Safe to run again."

    def handle(self, *args, **options):
        self.stdout.write(f"{add_defaults()} placeholder(s) added.")
