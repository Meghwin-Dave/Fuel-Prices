"""Turn a user-supplied start/finish string into coordinates, as cheaply as possible.

Resolution order (first match wins):
1. "lat,lng"                      -> no lookup at all
2. "City, ST" / "City, State"     -> offline US Census gazetteer (no API call)
3. anything else (address, ZIP)   -> Nominatim, one call, cached
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import clients, gazetteer
from .geo_text import US_STATES, normalize_state

_LATLNG_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")

# Generous boxes for the 50 states (contiguous US, Alaska, Hawaii).
_US_BOXES = (
    (24.3, 49.5, -125.0, -66.8),
    (51.0, 71.6, -180.0, -129.9),
    (18.8, 22.4, -160.5, -154.7),
)


class LocationError(ValueError):
    pass


@dataclass(frozen=True)
class Location:
    query: str
    lat: float
    lng: float
    label: str
    resolved_by: str  # "coordinates" | "gazetteer" | "nominatim"

    @property
    def point(self) -> tuple[float, float]:
        return (self.lat, self.lng)

    def as_dict(self) -> dict:
        return {
            "query": self.query,
            "label": self.label,
            "lat": round(self.lat, 6),
            "lng": round(self.lng, 6),
            "resolved_by": self.resolved_by,
        }


def in_usa(lat: float, lng: float) -> bool:
    return any(s <= lat <= n and w <= lng <= e for s, n, w, e in _US_BOXES)


def resolve(query: str, stats: clients.CallStats) -> Location:
    text = (query or "").strip()
    if not text:
        raise LocationError("Location is empty.")

    if m := _LATLNG_RE.match(text):
        lat, lng = float(m.group(1)), float(m.group(2))
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise LocationError(f"'{text}' is not a valid latitude,longitude pair.")
        loc = Location(text, lat, lng, f"{lat:.5f}, {lng:.5f}", "coordinates")
    else:
        loc = _from_gazetteer(text) or _from_nominatim(text, stats)
        if loc is None:
            raise LocationError(f"Could not find '{text}'. Try 'City, ST' or 'lat,lng'.")

    if not in_usa(loc.lat, loc.lng):
        raise LocationError(f"'{text}' resolves to a point outside the USA.")
    return loc


def _from_gazetteer(text: str) -> Location | None:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if parts and parts[-1].upper() in ("USA", "US", "UNITED STATES"):
        parts = parts[:-1]
    if len(parts) != 2:
        return None
    city, state = parts[0], normalize_state(re.sub(r"\s+\d{5}(-\d{4})?$", "", parts[1]))
    if state is None:
        return None
    hit = gazetteer.lookup(city, state)
    if hit is None:
        return None
    lat, lng, _ = hit
    return Location(text, lat, lng, f"{city.title()}, {state}", "gazetteer")


def _from_nominatim(text: str, stats: clients.CallStats) -> Location | None:
    hit = clients.geocode(text, stats)
    if hit is None:
        return None
    lat, lng, label = hit
    return Location(text, lat, lng, label, "nominatim")


__all__ = ["Location", "LocationError", "resolve", "US_STATES"]
