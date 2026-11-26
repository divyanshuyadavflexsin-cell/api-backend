from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User


class Command(BaseCommand):
    help = "DEVELOPMENT ONLY: creates or resets one admin with a known password, to try the panel."

    def add_arguments(self, parser):
        parser.add_argument("--email", default="dev.admin@pantheia.test")
        parser.add_argument("--password", default="Pantheia#Dev1")
        parser.add_argument(
            "--country", type=int, default=2, help="1 India, 2 Panama (where the imported attributes are)"
        )

    def handle(self, *args, email, password, country, **options):
        if not settings.DEBUG:
            raise CommandError("Only available in development (DEBUG=True).")
        user, created = User.objects.get_or_create(
            email=email,
            defaults={
                "user_type": "admin",
                "first_name": "Dev",
                "last_name": "Admin",
                "country_id": country,
                "status": 1,
            },
        )
        user.set_password(password)
        user.user_type, user.status, user.is_deleted, user.country_id = "admin", 1, False, country
        user.save()
        self.stdout.write(
            f"{'Created' if created else 'Reset'} the development admin {email}. Real users are untouched."
        )
