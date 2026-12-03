from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.notifications import scheduled_services


class Command(BaseCommand):
    help = "Tells customers an item has waited a day at the counter (daily)."

    def handle(self, *args, **options):
        run_job("package_pickup_waiting", scheduled_services.pickup_waiting, self.stdout.write)
