from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.notifications import scheduled_services


class Command(BaseCommand):
    help = "Warns about pick-up dates running out and closes the expired ones (daily)."

    def handle(self, *args, **options):
        run_job("package_pickup_expiry", scheduled_services.pickup_expiry, self.stdout.write)
