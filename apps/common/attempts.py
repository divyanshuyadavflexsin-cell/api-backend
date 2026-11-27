# ruff: noqa: E501
"""Counters for "how many times has this happened": wrong codes, sends, failed logins.

`cache.get` then `cache.set` loses updates: ten parallel guesses all read "0" and all write "1", so a limit of five tries
becomes fifty. `bump` uses the cache's atomic increment. It is only as shared as the cache itself: with the default
per-process cache every worker counts alone, so production must set `CACHE_URL` to a shared cache (Redis).
"""

from django.core.cache import cache


def bump(key: str, timeout: int) -> int:
    """Adds one to the counter and returns the new value. The counter expires `timeout` seconds after it was started."""
    if cache.add(key, 1, timeout=timeout):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # it expired between the two calls
        cache.set(key, 1, timeout=timeout)
        return 1


def count(key: str) -> int:
    return cache.get(key, 0)
