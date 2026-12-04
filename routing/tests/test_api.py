import json
import tempfile
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from routing import clients
from routing.models import FuelStation
from routing.stations import reset_index

# A straight east-west "interstate" along latitude 40 from Denver-ish to Kansas City-ish:
# -105 to -94.5 degrees is roughly 555 miles.
ROUTE_COORDS = [[-105.0 + i * 0.05, 40.0] for i in range(211)]  # [lng, lat] as OSRM returns


def osrm_response(coords=ROUTE_COORDS, distance_m=893_000.0):
    return {
        "code": "Ok",
        "routes": [
            {"geometry": {"type": "LineString", "coordinates": coords}, "distance": distance_m, "duration": 30000}
        ],
    }


def make_station(opis_id, lng, price, lat=40.0, name=None):
    return FuelStation.objects.create(
        opis_id=opis_id,
        name=name or f"STATION {opis_id}",
        address="I-70, EXIT 1",
        city="Somewhere",
        state="CO",
        retail_price=price,
        latitude=lat,
        longitude=lng,
        geocode_source="gazetteer",
    )


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class RouteApiTests(TestCase):
    def setUp(self):
        cache.clear()
        reset_index()
        make_station(1, -105.0, "3.50", name="START EXPENSIVE")
        make_station(2, -104.9, "3.10", name="START CHEAP")  # ~5 mi from start
        make_station(3, -101.0, "2.90", name="MIDWAY CHEAP")
        make_station(4, -100.0, "3.90", name="MIDWAY PRICEY")
        make_station(5, -99.0, "3.00", lat=41.0, name="OFF ROUTE")  # ~69 mi north: ignored
        self.addCleanup(reset_index)
        patcher = mock.patch.object(clients, "_get_json", return_value=osrm_response())
        self.osrm = patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, **params):
        params.setdefault("start", "40.0,-105.0")
        params.setdefault("finish", "40.0,-94.5")
        return self.client.get(reverse("route-plan"), params)

    def test_plan_structure_and_cost(self):
        res = self.get()
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["route"]["distance_miles"], 554.9)
        names = [s["station"]["name"] for s in body["fuel_stops"]]
        self.assertEqual(names, ["START CHEAP", "MIDWAY CHEAP"])
        self.assertNotIn("OFF ROUTE", json.dumps(body))
        # Gallons bought == gallons burnt, cost == sum of the stops.
        summary = body["summary"]
        self.assertAlmostEqual(summary["total_gallons_purchased"], 55.49, delta=0.02)
        self.assertAlmostEqual(summary["total_fuel_cost"], sum(s["cost"] for s in body["fuel_stops"]), delta=0.02)
        self.assertEqual(body["geojson"]["type"], "FeatureCollection")
        self.assertIn("/map/?", body["map_url"])

    def test_single_routing_call_then_cache(self):
        self.assertEqual(self.get().json()["meta"]["routing_api_calls"], 1)
        second = self.get().json()["meta"]
        self.assertEqual(second["routing_api_calls"], 0)
        self.assertEqual(second["cache_hits"], ["route"])
        self.assertEqual(self.osrm.call_count, 1)

    def test_map_page_reuses_cached_route(self):
        self.get()
        res = self.client.get(reverse("route-map"), {"start": "40.0,-105.0", "finish": "40.0,-94.5"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "MIDWAY CHEAP")
        self.assertEqual(self.osrm.call_count, 1)

    def test_post_json(self):
        res = self.client.post(
            reverse("route-plan"),
            data=json.dumps({"start": "40.0,-105.0", "finish": "40.0,-94.5", "start_fuel_percent": 100}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["vehicle"]["start_fuel_gallons"], 50.0)

    def test_missing_finish_is_400(self):
        res = self.client.get(reverse("route-plan"), {"start": "Denver, CO"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("finish", res.json()["error"]["fields"])

    def test_location_outside_usa_is_400(self):
        res = self.get(start="48.8566,2.3522")  # Paris
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["error"]["code"], "location_not_found")

    def test_city_state_resolves_offline(self):
        res = self.get(start="Denver, Colorado", finish="Kansas City, MO")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["start"]["resolved_by"], "gazetteer")
        self.assertEqual(body["meta"]["geocoding_api_calls"], 0)

    def test_gap_without_stations_is_422(self):
        FuelStation.objects.filter(opis_id__in=[3, 4]).delete()
        reset_index()
        res = self.get()
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "no_plan")

    def test_upstream_failure_is_502(self):
        self.osrm.side_effect = clients.ExternalServiceError("router.project-osrm.org returned HTTP 503")
        res = self.get()
        self.assertEqual(res.status_code, 502)


class LoadFuelPricesCommandTests(TestCase):
    def test_loads_us_rows_dedupes_and_skips_canada(self):
        csv_text = (
            "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
            '20,PILOT TRAVEL CENTER #1243,"I-8, EXIT 119",Gila Bend,AZ,930,3.899\n'
            '20,PILOT #1243,"I-8, EXIT 119",Gila Bend,AZ,930,3.799\n'
            "7,WOODSHED OF BIG CABIN,I-44 EXIT 283,Big Cabin,OK,307,3.00733333\n"
            "99,CANADA STOP,HWY 1,Calgary,AB,1,4.10\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prices.csv"
            path.write_text(csv_text, encoding="utf-8")
            call_command("load_fuel_prices", str(path), stdout=mock.MagicMock())
        self.assertEqual(FuelStation.objects.count(), 2)
        pilot = FuelStation.objects.get(opis_id=20)
        self.assertEqual(str(pilot.retail_price), "3.799000")
        self.assertAlmostEqual(pilot.latitude, 32.95, delta=0.1)
        self.assertFalse(FuelStation.objects.filter(state="AB").exists())
