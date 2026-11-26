import os
from collections.abc import Iterator
from typing import Protocol
from urllib.parse import unquote, urlparse


class LegacySource(Protocol):
    """Where the old data comes from. Tests use an in-memory one."""

    def rows(self, table: str) -> Iterator[dict]: ...


class MySQLSource:
    """Streams rows from the legacy MySQL database. Read only: it never writes.

    The session is set to UTC, because the old app wrote UTC (its timezone setting is UTC). Without that, a MySQL
    server on a local clock (such as India's +05:30) would return every time shifted.
    """

    def __init__(self, url: str | None = None) -> None:
        import pymysql

        parts = urlparse(url or os.environ["LEGACY_MYSQL_URL"])
        self._conn = pymysql.connect(
            host=parts.hostname, port=parts.port or 3306, user=unquote(parts.username or ""),
            password=unquote(parts.password or ""), database=parts.path.lstrip("/"), charset="utf8mb4",
            cursorclass=pymysql.cursors.SSDictCursor, read_timeout=300,
        )  # fmt: skip
        with self._conn.cursor() as cur:
            cur.execute("SET time_zone = '+00:00'")

    def rows(self, table: str) -> Iterator[dict]:
        with self._conn.cursor() as cur:
            cur.execute(f"SELECT * FROM `{table}`")  # noqa: S608  (table names come from the registry, not from users)
            yield from cur

    def close(self) -> None:
        self._conn.close()
