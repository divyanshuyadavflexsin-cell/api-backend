from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.notifications import scheduled_services


class Command(BaseCommand):
    help = "Tells the followers of a store about its running announcements (daily)."

    def handle(self, *args, **options):
        run_job("notify_announcements", scheduled_services.announcements, self.stdout.write)
