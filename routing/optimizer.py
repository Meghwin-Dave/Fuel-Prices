"""Cheapest refuelling plan along a fixed route ("gas station problem" on a line).

Pure Python + numpy, no Django: easy to unit-test and reason about.

Two implementations:

* `plan_fuel_stops` (used by the API): exact dynamic programme over the stations in
  route order, with fuel discretised to 0.1 mile (0.01 gal at 10 mpg). It minimises
      fuel cost + stop_penalty x number_of_stops
  A small stop penalty stops the plan from pulling over to save $0.30 on 1 gallon;
  with stop_penalty=0 it is the pure cheapest plan.
* `greedy_plan`: the textbook greedy for the pure-cost problem (no penalty). If a
  cheaper station is within range, buy just enough to reach it; otherwise fill up and
  go to the cheapest station in range. Used as an independent check in the tests.

DP state: cheapest cost to be at station i holding f units of fuel. Passing a station
without buying is free, so only consecutive stations need transitions:
    after[f']  = min(arrive[f'],  min_{f<=f'} (arrive[f] - f*c) + f'*c + penalty)
    arrive_next[f] = after[f + distance]
The inner min is a prefix minimum (`np.minimum.accumulate`), so each station costs
O(levels) vectorised work: ~5k levels x a few hundred stations = a few ms.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

EPS = 1e-9
UNIT_MILES = 0.1  # fuel / distance resolution of the DP


@dataclass(frozen=True)
class Candidate:
    mile: float  # position along the route, miles from the start
    price: float  # USD per gallon
    ref: Any = None  # whatever the caller wants back (e.g. a station id)


@dataclass(frozen=True)
class Purchase:
    candidate: Candidate
    gallons: float
    cost: float
    fuel_on_arrival: float  # gallons in the tank when pulling in


class InfeasibleRouteError(Exception):
    """A stretch of the route is longer than one tank's range with no station on it."""

    def __init__(self, from_mile: float, to_mile: float):
        self.from_mile, self.to_mile = from_mile, to_mile
        super().__init__(
            f"No reachable fuel station between mile {from_mile:.0f} and mile {to_mile:.0f}."
        )


def _check_args(total_miles, range_miles, mpg, start_gallons):
    if total_miles < 0 or range_miles <= 0 or mpg <= 0:
        raise ValueError("total_miles must be >= 0; range_miles and mpg must be > 0")
    if start_gallons < -EPS or start_gallons > range_miles / mpg + EPS:
        raise ValueError("start_gallons must be between 0 and the tank capacity")


def _shift(arr: np.ndarray, d: int) -> np.ndarray:
    """Drive d units: holding f+d units before means holding f after."""
    out = np.full_like(arr, np.inf)
    if d < len(arr):
        out[: len(arr) - d] = arr[d:]
    return out


def plan_fuel_stops(
    candidates: Sequence[Candidate],
    total_miles: float,
    range_miles: float,
    mpg: float,
    start_gallons: float = 0.0,
    stop_penalty: float = 0.0,
) -> list[Purchase]:
    _check_args(total_miles, range_miles, mpg, start_gallons)
    gal_per_unit = UNIT_MILES / mpg
    levels_n = int(round(range_miles / UNIT_MILES)) + 1
    levels = np.arange(levels_n, dtype=float)
    total_u = int(round(total_miles / UNIT_MILES))

    nodes = sorted((c for c in candidates if -EPS <= c.mile <= total_miles + EPS), key=lambda c: c.mile)
    pos = [min(max(int(round(c.mile / UNIT_MILES)), 0), total_u) for c in nodes]

    arrive = np.full(levels_n, np.inf)
    arrive[min(int(round(start_gallons / gal_per_unit)), levels_n - 1)] = 0.0
    choices: list[np.ndarray] = []  # per node: level we bought up from, or -1
    cur = 0
    idx_dtype = np.int16 if levels_n < 32_000 else np.int32
    for node, p in zip(nodes, pos):
        arrive = _shift(arrive, p - cur)
        if not np.isfinite(arrive).any():
            raise InfeasibleRouteError(cur * UNIT_MILES, p * UNIT_MILES)
        c = node.price * gal_per_unit
        g = arrive - levels * c
        prefix = np.minimum.accumulate(g)
        arg = np.maximum.accumulate(np.where(g == prefix, np.arange(levels_n), 0))
        buy = prefix + levels * c + stop_penalty
        take = buy < arrive - 1e-12
        arrive = np.where(take, buy, arrive)
        choices.append(np.where(take, arg, -1).astype(idx_dtype))
        cur = p

    final = _shift(arrive, total_u - cur)
    if not np.isfinite(final).any():
        raise InfeasibleRouteError(cur * UNIT_MILES, total_miles)

    # Walk back from the cheapest way to arrive, recovering what was bought where.
    level = int(np.argmin(final))
    next_pos = total_u
    purchases: list[Purchase] = []
    for node, p, choice in zip(reversed(nodes), reversed(pos), reversed(choices)):
        after = level + (next_pos - p)
        before = int(choice[after])
        if before >= 0:
            gallons = (after - before) * gal_per_unit
            purchases.append(Purchase(node, gallons, gallons * node.price, before * gal_per_unit))
            level = before
        else:
            level = after
        next_pos = p
    purchases.reverse()
    return purchases


def greedy_plan(
    candidates: Sequence[Candidate],
    total_miles: float,
    range_miles: float,
    mpg: float,
    start_gallons: float = 0.0,
) -> list[Purchase]:
    """Classic greedy (no stop penalty). Kept as an independent reference: the tests
    check that `plan_fuel_stops(..., stop_penalty=0)` reaches the same minimum cost."""
    if total_miles < 0 or range_miles <= 0 or mpg <= 0:
        raise ValueError("total_miles must be >= 0; range_miles and mpg must be > 0")
    capacity = range_miles / mpg
    if start_gallons < -EPS or start_gallons > capacity + EPS:
        raise ValueError("start_gallons must be between 0 and the tank capacity")

    nodes = sorted((c for c in candidates if -EPS <= c.mile <= total_miles + EPS), key=lambda c: c.mile)
    miles = [c.mile for c in nodes]
    purchases: list[Purchase] = []

    fuel = arrival_fuel = start_gallons
    here_mile, here_price, i = 0.0, float("inf"), -1  # the origin is a "station" that sells nothing

    while True:
        reach_end = here_mile + range_miles
        dest_in_range = total_miles - here_mile <= range_miles + EPS
        hi = bisect_right(miles, min(reach_end, total_miles) + EPS)  # nodes[i+1:hi] are reachable on a full tank
        window = range(i + 1, hi)

        target = next((j for j in window if nodes[j].price < here_price - EPS), None)
        if target is not None:
            # A cheaper station is in range: buy only what is needed to get there.
            need = (nodes[target].mile - here_mile) / mpg
            buy = max(0.0, need - fuel)
        elif dest_in_range:
            need = (total_miles - here_mile) / mpg
            buy = max(0.0, need - fuel)
        else:
            if not window:
                raise InfeasibleRouteError(here_mile, min(reach_end, total_miles))
            # Nothing cheaper ahead: fill up here and go to the cheapest station in range
            # (the farthest one on ties: same cost, fewer stops).
            target = min(window, key=lambda j: (nodes[j].price, -nodes[j].mile))
            need = (nodes[target].mile - here_mile) / mpg
            buy = capacity - fuel

        if buy > EPS:
            if i < 0:  # at the origin, with nothing to buy
                next_mile = nodes[target].mile if target is not None else total_miles
                first = nodes[i + 1].mile if i + 1 < len(nodes) else total_miles
                raise InfeasibleRouteError(here_mile, min(next_mile, first))
            purchases.append(
                Purchase(nodes[i], gallons=buy, cost=buy * nodes[i].price, fuel_on_arrival=arrival_fuel)
            )
            fuel += buy

        if target is None:  # heading to the destination
            return purchases

        fuel -= need
        fuel = max(fuel, 0.0)
        arrival_fuel = fuel
        i, here_mile, here_price = target, nodes[target].mile, nodes[target].price
