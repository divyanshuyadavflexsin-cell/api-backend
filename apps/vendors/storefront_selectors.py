"""Stores near the shopper (Laravel: the `6371*acos(...)` haversine SQL in every home / category handler)."""

import math
from dataclasses import dataclass

from django.conf import settings

from .models import StoreAddress

EARTH_RADIUS_KM = 6371.0
RADIUS_TIERS = (1, 2, 3)  # Laravel widened the radius twice when no store was found


@dataclass(frozen=True)
class NearbyStore:
    id: int
    name: str
    distance: float | None  # km, None when the shopper or the store has no usable coordinates


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _coordinate(raw: str | None, limit: float) -> float | None:
    try:
        number = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and -limit <= number <= limit else None


def nearby_stores(*, country_id: int, language_id: int, lat: float | None, lng: float | None) -> list[NearbyStore]:
    """Open stores of the country, nearest first. Only approved (`status`) and not deleted stores are shop windows.

    Without a location every store of the country is offered. A store whose coordinates are missing or unreadable
    stays in the list (last), so one bad address never hides a vendor.
    """
    rows = StoreAddress.objects.filter(
        language_id=language_id,
        is_deleted=False,
        store__country_id=country_id,
        store__is_deleted=False,
        store__status=True,
    ).values_list("store_id", "store_name", "latitude", "longitude")
    best: dict[int, NearbyStore] = {}
    for store_id, name, raw_lat, raw_lng in rows:
        distance = None
        if lat is not None and lng is not None:
            s_lat, s_lng = _coordinate(raw_lat, 90.0), _coordinate(raw_lng, 180.0)
            if s_lat is not None and s_lng is not None:
                distance = haversine_km(lat, lng, s_lat, s_lng)
        current = best.get(store_id)
        if current is None or (distance is not None and (current.distance is None or distance < current.distance)):
            best[store_id] = NearbyStore(store_id, name or "", distance)

    stores = sorted(best.values(), key=lambda s: (s.distance is None, s.distance or 0, s.id))
    if lat is None or lng is None:
        return stores
    known = [s for s in stores if s.distance is not None]
    unknown = [s for s in stores if s.distance is None]  # always offered, last: one bad address hides no vendor
    radius = float(settings.STOREFRONT_RADIUS_KM)
    for tier in RADIUS_TIERS:  # the first radius that finds a store with a known distance
        picked = [s for s in known if s.distance < radius * tier]
        if picked:
            return [*picked, *unknown]
    return unknown
