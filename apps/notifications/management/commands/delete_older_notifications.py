from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.notifications import scheduled_services


class Command(BaseCommand):
    help = "Marks notifications older than the user's own period as deleted (daily)."

    def handle(self, *args, **options):
        run_job("delete_older_notifications", scheduled_services.delete_older, self.stdout.write)
