import random

from django.test import SimpleTestCase

from routing.optimizer import Candidate, InfeasibleRouteError, greedy_plan, plan_fuel_stops

RANGE, MPG = 500.0, 10.0


def total(purchases):
    return sum(p.cost for p in purchases)


def gallons(purchases):
    return sum(p.gallons for p in purchases)


class OptimizerTests(SimpleTestCase):
    def test_short_trip_buys_only_what_is_needed_at_start(self):
        plan = plan_fuel_stops([Candidate(0, 3.0, "a")], 200, RANGE, MPG)
        self.assertEqual(len(plan), 1)
        self.assertAlmostEqual(plan[0].gallons, 20.0)
        self.assertAlmostEqual(plan[0].cost, 60.0)

    def test_full_tank_at_start_needs_no_stops_for_short_trip(self):
        plan = plan_fuel_stops([Candidate(0, 3.0)], 400, RANGE, MPG, start_gallons=50)
        self.assertEqual(plan, [])

    def test_buys_just_enough_to_reach_cheaper_station(self):
        stations = [Candidate(0, 4.0, "pricey"), Candidate(100, 3.0, "cheap")]
        plan = plan_fuel_stops(stations, 550, RANGE, MPG)
        self.assertEqual([p.candidate.ref for p in plan], ["pricey", "cheap"])
        self.assertAlmostEqual(plan[0].gallons, 10.0)  # 100 miles
        self.assertAlmostEqual(plan[1].gallons, 45.0)  # remaining 450 miles
        self.assertAlmostEqual(total(plan), 10 * 4.0 + 45 * 3.0)

    def test_fills_up_when_next_stations_are_more_expensive(self):
        stations = [Candidate(0, 3.0, "cheap"), Candidate(450, 4.0, "pricey")]
        plan = plan_fuel_stops(stations, 700, RANGE, MPG)
        self.assertAlmostEqual(plan[0].gallons, 50.0)  # full tank of the cheap fuel
        self.assertAlmostEqual(plan[1].gallons, 20.0)  # arrive with 5 gal, need 25 for 250 mi
        self.assertAlmostEqual(plan[1].fuel_on_arrival, 5.0)

    def test_gallons_bought_equal_gallons_used(self):
        stations = [Candidate(m, 3 + (m % 7) / 10) for m in range(0, 2000, 37)]
        plan = plan_fuel_stops(stations, 2000, RANGE, MPG)
        self.assertAlmostEqual(gallons(plan), 200.0, places=6)

    def test_gap_longer_than_range_is_infeasible(self):
        with self.assertRaises(InfeasibleRouteError) as ctx:
            plan_fuel_stops([Candidate(0, 3.0), Candidate(300, 3.0)], 900, RANGE, MPG)
        self.assertAlmostEqual(ctx.exception.from_mile, 300)

    def test_empty_tank_without_station_at_start_is_infeasible(self):
        with self.assertRaises(InfeasibleRouteError):
            plan_fuel_stops([Candidate(50, 3.0)], 100, RANGE, MPG, start_gallons=0)

    def test_dp_matches_greedy_optimum_on_random_routes(self):
        rng = random.Random(42)
        for _ in range(40):
            length = rng.uniform(300, 3000)
            stations = [Candidate(0.0, round(rng.uniform(2.8, 4.2), 3))]
            stations += [
                Candidate(round(rng.uniform(0, length), 1), round(rng.uniform(2.8, 4.2), 3))
                for _ in range(rng.randint(int(length / 60), int(length / 15)))
            ]
            try:
                greedy = greedy_plan(stations, length, RANGE, MPG)
            except InfeasibleRouteError:
                with self.assertRaises(InfeasibleRouteError):
                    plan_fuel_stops(stations, length, RANGE, MPG)
                continue
            dp = plan_fuel_stops(stations, length, RANGE, MPG, stop_penalty=0)
            # DP works on a 0.1 mile grid: allow a cent per stop of rounding.
            self.assertAlmostEqual(total(dp), total(greedy), delta=0.01 * (len(greedy) + 1))
            self.assertAlmostEqual(gallons(dp), length / MPG, delta=0.01)

    def test_stop_penalty_trades_cents_for_fewer_stops(self):
        # Every 40 miles a station 1 cent cheaper than the last: pure cost-optimal
        # plan stops at nearly all of them.
        stations = [Candidate(m, 3.50 - m / 4000) for m in range(0, 1200, 40)]
        cheapest = plan_fuel_stops(stations, 1200, RANGE, MPG, stop_penalty=0)
        relaxed = plan_fuel_stops(stations, 1200, RANGE, MPG, stop_penalty=5)
        self.assertLess(len(relaxed), len(cheapest))
        self.assertLessEqual(len(relaxed), 4)
        self.assertGreaterEqual(total(relaxed), total(cheapest) - 1e-9)
        self.assertLess(total(relaxed) - total(cheapest), 5 * (len(cheapest) - len(relaxed)))
