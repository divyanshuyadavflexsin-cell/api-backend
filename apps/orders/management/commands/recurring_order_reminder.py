from django.core.management.base import BaseCommand

from apps.common.job_lock import run_job
from apps.orders import recurring_reminders


class Command(BaseCommand):
    help = (
        "Syncs the next billing date of recurring orders and mails customers 5 days before the next one (daily 09:00)."
    )

    def handle(self, *args, **options):
        run_job("recurring_order_reminder", recurring_reminders.run, self.stdout.write)
