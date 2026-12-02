from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.notifications import scheduled_services


class Command(BaseCommand):
    help = "Tells vendors when a product's stock is at its minimum (daily)."

    def handle(self, *args, **options):
        run_job("min_threshold_reached", scheduled_services.low_stock, self.stdout.write)
