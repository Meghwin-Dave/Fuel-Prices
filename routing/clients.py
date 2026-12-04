"""HTTP clients for the free external services, with caching.

* OSRM (router.project-osrm.org): one call per new start/finish pair, then cached.
* Nominatim: only for free-text locations the offline gazetteer cannot resolve.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .geo import simplify

logger = logging.getLogger(__name__)
_session = requests.Session()


class ExternalServiceError(Exception):
    """The routing / geocoding provider failed or timed out (maps to HTTP 502)."""


class NoRouteError(Exception):
    """The provider answered, but there is no drivable route (maps to HTTP 422)."""


@dataclass
class CallStats:
    """Counts the external API calls one request made, reported back in `meta`."""

    routing_calls: int = 0
    geocoding_calls: int = 0
    cache_hits: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RouteData:
    coordinates: np.ndarray  # full geometry, Nx2 (lat, lng): used for the corridor search
    display_coordinates: list[list[float]]  # simplified GeoJSON [lng, lat] pairs for the response/map
    distance_meters: float
    duration_seconds: float


def _conf(key):
    return settings.FUEL_PLANNER[key]


def _get_json(url: str, params: dict | None = None) -> dict | list:
    try:
        resp = _session.get(
            url,
            params=params,
            timeout=_conf("HTTP_TIMEOUT_SECONDS"),
            headers={"User-Agent": _conf("USER_AGENT")},
        )
    except requests.RequestException as exc:
        raise ExternalServiceError(f"Could not reach {url.split('/')[2]}: {exc}") from exc
    if resp.status_code >= 500 or resp.status_code == 429:
        raise ExternalServiceError(f"{url.split('/')[2]} returned HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ExternalServiceError(f"{url.split('/')[2]} returned invalid JSON") from exc


def get_route(start: tuple[float, float], finish: tuple[float, float], stats: CallStats) -> RouteData:
    """Driving route between two (lat, lng) points. Exactly one OSRM call on a cache miss."""
    key = "osrm:v2:%.5f,%.5f:%.5f,%.5f" % (*start, *finish)
    cached = cache.get(key)
    if cached is not None:
        stats.cache_hits.append("route")
        return cached

    waypoints = f"{start[1]:.6f},{start[0]:.6f};{finish[1]:.6f},{finish[0]:.6f}"
    stats.routing_calls += 1
    data = _get_json(
        f"{_conf('OSRM_URL')}/route/v1/driving/{waypoints}",
        {"overview": "full", "geometries": "geojson", "alternatives": "false", "steps": "false"},
    )
    code = data.get("code") if isinstance(data, dict) else None
    if code in ("NoRoute", "NoSegment"):
        raise NoRouteError("No drivable route was found between the start and finish.")
    if code != "Ok" or not data.get("routes"):
        raise ExternalServiceError(f"Routing service error: {data.get('message') or code}")

    route = data["routes"][0]
    coords = np.asarray(route["geometry"]["coordinates"], dtype=float)[:, ::-1].copy()  # -> (lat, lng)
    display = np.round(simplify(coords, tolerance_deg=0.0005)[:, ::-1], 5)  # computed once, then cached
    result = RouteData(
        coordinates=coords,
        display_coordinates=display.tolist(),
        distance_meters=float(route["distance"]),
        duration_seconds=float(route["duration"]),
    )
    cache.set(key, result)
    logger.info("OSRM route fetched: %.0f km, %d points", result.distance_meters / 1000, len(result.coordinates))
    return result


def geocode(query: str, stats: CallStats) -> tuple[float, float, str] | None:
    """Free-text US geocoding via Nominatim. Returns (lat, lng, display_name) or None."""
    key = "nominatim:v1:" + hashlib.sha1(query.strip().lower().encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        stats.cache_hits.append("geocode")
        return cached or None  # "" caches a miss

    stats.geocoding_calls += 1
    data = _get_json(
        f"{_conf('NOMINATIM_URL')}/search",
        {"q": query, "format": "jsonv2", "countrycodes": "us", "limit": 1},
    )
    result = None
    if isinstance(data, list) and data:
        hit = data[0]
        result = (float(hit["lat"]), float(hit["lon"]), hit.get("display_name", query))
    cache.set(key, result or "")
    return result
