"""Orchestrates one trip plan: resolve locations -> route -> candidate stations -> optimise."""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from django.conf import settings

from . import clients, locations
from .geo import haversine_miles, project_onto_route, resample
from .optimizer import Candidate, InfeasibleRouteError, plan_fuel_stops
from .stations import get_index

METERS_PER_MILE = 1609.344


@dataclass(frozen=True)
class TripRequest:
    start: str
    finish: str
    start_fuel_percent: float = 0.0  # 0 = empty tank: fill up near the start
    corridor_miles: float | None = None
    stop_penalty: float | None = None  # USD added per stop when optimising (not to the bill)


class TripPlanningError(Exception):
    """Valid input, but no plan is possible (e.g. a >500 mile gap without stations)."""


def plan_trip(req: TripRequest) -> dict:
    t0 = time.perf_counter()
    conf = settings.FUEL_PLANNER
    range_miles = float(conf["VEHICLE_RANGE_MILES"])
    mpg = float(conf["MILES_PER_GALLON"])
    capacity = range_miles / mpg
    corridor = float(req.corridor_miles or conf["CORRIDOR_MILES"])
    stop_penalty = float(conf["STOP_PENALTY_USD"] if req.stop_penalty is None else req.stop_penalty)
    stats = clients.CallStats()

    start = locations.resolve(req.start, stats)
    finish = locations.resolve(req.finish, stats)
    route = clients.get_route(start.point, finish.point, stats)

    pts, cum = resample(route.coordinates, step_miles=0.5)
    total_miles = route.distance_meters / METERS_PER_MILE
    if cum[-1] > 0:  # align our geometry's length with OSRM's road distance
        cum = cum * (total_miles / cum[-1])

    idx = get_index()
    within, mile, offset = project_onto_route(pts, cum, idx.lat, idx.lng, corridor)
    on_route = np.flatnonzero(within)

    candidates = [Candidate(mile=float(mile[i]), price=float(idx.price[i]), ref=(int(i), float(offset[i]), False)) for i in on_route]

    # Departure fill-up: cheapest station near the start, treated as mile 0.
    warnings: list[str] = []
    origin_radius = float(conf["ORIGIN_RADIUS_MILES"])
    near_start = idx.within(start.lat, start.lng, origin_radius)
    if len(near_start):
        o = int(near_start[np.argmin(idx.price[near_start])])
        o_dist = float(haversine_miles(start.lat, start.lng, idx.lat[o], idx.lng[o]))
    else:
        o, o_dist = idx.nearest(start.lat, start.lng)
        warnings.append(
            f"No fuel station within {origin_radius:.0f} miles of the start; the nearest one "
            f"({o_dist:.0f} miles away) is used for the initial fill-up."
        )
    candidates = [c for c in candidates if c.ref[0] != o]
    candidates.append(Candidate(mile=0.0, price=float(idx.price[o]), ref=(o, o_dist, True)))

    start_gallons = capacity * req.start_fuel_percent / 100.0
    try:
        purchases = plan_fuel_stops(candidates, total_miles, range_miles, mpg, start_gallons, stop_penalty)
    except InfeasibleRouteError as exc:
        raise TripPlanningError(
            f"{exc} The vehicle's range is {range_miles:.0f} miles; try a larger corridor_miles."
        ) from exc

    stops = []
    for n, p in enumerate(purchases, start=1):
        i, off, departure = p.candidate.ref
        stops.append(
            {
                "stop": n,
                "station": idx.records[i],
                "route_mile": round(p.candidate.mile, 1),
                # departure fill-up: distance from the start point; otherwise from the road
                "type": "departure" if departure else "en_route",
                "distance_off_route_miles": round(off, 1),
                "price_per_gallon": round(p.candidate.price, 3),
                "fuel_on_arrival_gallons": round(p.fuel_on_arrival, 2),
                "gallons_purchased": round(p.gallons, 2),
                "cost": round(p.cost, 2),
            }
        )

    total_cost = sum(p.cost for p in purchases)
    gallons_bought = sum(p.gallons for p in purchases)
    route_geojson = {"type": "LineString", "coordinates": route.display_coordinates}

    return {
        "start": start.as_dict(),
        "finish": finish.as_dict(),
        "route": {
            "distance_miles": round(total_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 2),
            "geometry": route_geojson,
        },
        "vehicle": {
            "range_miles": range_miles,
            "miles_per_gallon": mpg,
            "tank_capacity_gallons": capacity,
            "start_fuel_gallons": round(start_gallons, 2),
        },
        "fuel_stops": stops,
        "summary": {
            "total_fuel_cost": round(total_cost, 2),
            "total_gallons_purchased": round(gallons_bought, 2),
            "gallons_used": round(total_miles / mpg, 2),
            "average_price_per_gallon": round(total_cost / gallons_bought, 3) if gallons_bought else None,
            "number_of_stops": len(stops),
            "stations_considered": len(candidates),
        },
        "geojson": _feature_collection(route_geojson, start, finish, stops),
        "warnings": warnings,
        "meta": {
            "routing_api_calls": stats.routing_calls,
            "geocoding_api_calls": stats.geocoding_calls,
            "cache_hits": stats.cache_hits,
            "corridor_miles": corridor,
            "stop_penalty_usd": stop_penalty,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        },
    }


def _feature_collection(line: dict, start, finish, stops: list[dict]) -> dict:
    def point(lat, lng, props):
        return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lng, lat]}, "properties": props}

    features = [{"type": "Feature", "geometry": line, "properties": {"kind": "route"}}]
    features.append(point(start.lat, start.lng, {"kind": "start", "label": start.label}))
    features.append(point(finish.lat, finish.lng, {"kind": "finish", "label": finish.label}))
    for s in stops:
        st = s["station"]
        features.append(
            point(
                st["lat"],
                st["lng"],
                {
                    "kind": "fuel_stop",
                    "stop": s["stop"],
                    "name": st["name"],
                    "city": f"{st['city']}, {st['state']}",
                    "address": st["address"],
                    "price_per_gallon": s["price_per_gallon"],
                    "gallons_purchased": s["gallons_purchased"],
                    "cost": s["cost"],
                    "route_mile": s["route_mile"],
                },
            )
        )
    return {"type": "FeatureCollection", "features": features}
