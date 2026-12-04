"""In-memory index of all fuel stations, built once per process from the database.

~6.6k rows -> a few numpy arrays. Rebuilding on every request would cost a DB
round-trip plus array construction; keeping it in memory makes the hot path pure numpy.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

from .geo import haversine_miles
from .models import FuelStation

_lock = threading.Lock()
_index: StationIndex | None = None


@dataclass
class StationIndex:
    ids: np.ndarray
    lat: np.ndarray
    lng: np.ndarray
    price: np.ndarray
    records: list[dict]  # public fields, aligned with the arrays

    def __len__(self) -> int:
        return len(self.ids)

    def within(self, lat: float, lng: float, radius_miles: float) -> np.ndarray:
        """Indices of stations within `radius_miles` (great-circle) of a point."""
        return np.flatnonzero(haversine_miles(lat, lng, self.lat, self.lng) <= radius_miles)

    def nearest(self, lat: float, lng: float) -> tuple[int, float]:
        d = haversine_miles(lat, lng, self.lat, self.lng)
        i = int(np.argmin(d))
        return i, float(d[i])


def _build() -> StationIndex:
    rows = list(
        FuelStation.objects.values_list(
            "id", "opis_id", "name", "address", "city", "state", "retail_price", "latitude", "longitude"
        )
    )
    if not rows:
        raise RuntimeError("No fuel stations loaded. Run: python manage.py load_fuel_prices")
    records = [
        {
            "id": r[0],
            "opis_id": r[1],
            "name": r[2],
            "address": r[3],
            "city": r[4],
            "state": r[5],
            "lat": r[7],
            "lng": r[8],
        }
        for r in rows
    ]
    lat = np.array([r[7] for r in rows])
    lng = np.array([r[8] for r in rows])
    return StationIndex(
        ids=np.array([r[0] for r in rows]),
        lat=lat,
        lng=lng,
        price=np.array([float(r[6]) for r in rows]),
        records=records,
    )


def get_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = _build()
    return _index


def reset_index() -> None:
    """Drop the cached index (tests, or after reloading prices in-process)."""
    global _index
    with _lock:
        _index = None
