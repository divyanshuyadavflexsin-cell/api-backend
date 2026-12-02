"""Scheduled jobs: one run at a time, and one place that prints what a run did.

Laravel: `->withoutOverlapping()` on the scheduler. Here the lock is a PostgreSQL advisory lock held for the run, so two
copies of a job started by two cron entries, two servers or a slow previous run never work on the same rows together.
The lock is released when the run ends (or when the database connection dies, so a crashed run never blocks the next).
"""

import hashlib
import logging
from collections.abc import Callable
from contextlib import contextmanager

from django.db import connection

log = logging.getLogger(__name__)


def _key(name: str) -> int:
    return int.from_bytes(hashlib.sha256(f"pantheia-job:{name}".encode()).digest()[:8], "big", signed=True)


@contextmanager
def job_lock(name: str):
    """Yields True when this run holds the lock, False when another run of the same job has it."""
    key = _key(name)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [key])
        got = bool(cursor.fetchone()[0])
    try:
        yield got
    finally:
        if got:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [key])


def run_job(name: str, work: Callable[[], dict | int], write: Callable[[str], object]) -> dict | None:
    """Runs `work` under the lock. Returns what it returned, or None when another run holds the lock.

    A failing job raises (so cron mails/logs the traceback and the exit code is not 0); it never leaves the lock."""
    with job_lock(name) as got:
        if not got:
            write(f"{name}: another run is still working, skipped.")
            log.warning("job %s skipped: another run holds the lock", name)
            return None
        result = work()
    summary = result if isinstance(result, dict) else {"done": result}
    write(f"{name}: " + ", ".join(f"{k} {v}" for k, v in summary.items()))
    log.info("job %s finished: %s", name, summary)
    return summary
