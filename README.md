# Fuel Route Planner API (Django)

Give it a start and a finish anywhere in the USA. It returns the driving route, where to
buy fuel along the way (cheapest overall, for a truck with a **500 mile range** at
**10 mpg**), the total fuel cost, and a map.

* **One routing API call per new trip, and none on a repeat.** Start and finish are geocoded offline,
  and the route is cached.
* **About 0.5–1.5 s for a cold request, mostly the routing call. Under 100 ms when the route is cached.**
* **The fuel plan is exact.** A dynamic programme finds the cheapest plan. It is checked against the
  textbook greedy algorithm, and a small per-stop penalty stops it from pulling over to save a few cents.

Built with Django 6.1.4 (latest stable), Python 3.13 and NumPy. There is no GIS stack, no API keys and no paid services.

---

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
python manage.py migrate
python manage.py load_fuel_prices # loads data/fuel-prices-for-be-assessment.csv (~2 s)
python manage.py runserver
```

* API: `http://127.0.0.1:8000/api/route/?start=New York, NY&finish=Los Angeles, CA`
* Map: `http://127.0.0.1:8000/map/?start=New York, NY&finish=Los Angeles, CA` (or `/` for a form)
* Tests: `python manage.py test routing` (23 tests, no network needed)
* Postman: import `postman_collection.json` (`{{base_url}}` defaults to `http://127.0.0.1:8000`)

## API

### `GET /api/route/`  ·  `POST /api/route/` (JSON body, same fields)

| param | required | description |
|---|---|---|
| `start`, `finish` | yes | `"City, ST"`, `"City, State"`, `"lat,lng"`, or any US address or ZIP |
| `start_fuel_percent` | no | fuel in the tank at departure, 0–100. Default **0**: the truck fills up near the start |
| `corridor_miles` | no | how far from the road a station may be, 1–50. Default **10** |
| `stop_penalty` | no | USD added per stop while optimising, 0–500. Default **5**. Use `0` for the pure cheapest plan |

```jsonc
{
  "start":  { "query": "Chicago, IL", "label": "Chicago, IL", "lat": 41.837, "lng": -87.685, "resolved_by": "gazetteer" },
  "finish": { "query": "Nashville, TN", "label": "Nashville, TN", "lat": 36.172, "lng": -86.785, "resolved_by": "gazetteer" },
  "route":  { "distance_miles": 467.4, "duration_hours": 8.85,
              "geometry": { "type": "LineString", "coordinates": [[-87.68488, 41.83705], "..."] } },
  "vehicle": { "range_miles": 500, "miles_per_gallon": 10, "tank_capacity_gallons": 50, "start_fuel_gallons": 0 },
  "fuel_stops": [
    { "stop": 1, "type": "departure",
      "station": { "id": 11156, "opis_id": 70180, "name": "Gulf", "address": "SR-83", "city": "Bensenville", "state": "IL", "lat": 41.958, "lng": -87.944 },
      "route_mile": 0.0, "distance_off_route_miles": 15.7, "price_per_gallon": 3.059,
      "fuel_on_arrival_gallons": 0.0, "gallons_purchased": 46.74, "cost": 142.98 }
  ],
  "summary": { "total_fuel_cost": 142.98, "total_gallons_purchased": 46.74, "gallons_used": 46.74,
               "average_price_per_gallon": 3.059, "number_of_stops": 1, "stations_considered": 144 },
  "geojson": { "type": "FeatureCollection", "features": ["route LineString, start/finish Points, one Point per stop"] },
  "map_url": "http://127.0.0.1:8000/map/?start=Chicago%2C+IL&finish=Nashville%2C+TN",
  "warnings": [],
  "meta": { "routing_api_calls": 1, "geocoding_api_calls": 0, "cache_hits": [], "corridor_miles": 10, "stop_penalty_usd": 5, "elapsed_ms": 794.5 }
}
```

You get the map two ways:

* `geojson` is ready for Leaflet, Mapbox or geojson.io.
* `map_url` opens a Leaflet page that draws the route and numbered fuel stops, with popups showing each stop's price, gallons and cost.
  The page reads the route from cache, so opening it does **not** call the routing API again.

Errors come back as `{"error": {"code", "message"}}`:

| status | when |
|---|---|
| 400 | bad or missing input, or a location that can't be found or is outside the USA |
| 422 | no drivable route, or a stretch of more than 500 miles with no station |
| 502 | the routing or geocoding provider failed |

## How it works

```
start/finish ──► locations.resolve() ──► clients.get_route() ──► geo.resample() + project_onto_route()
   (offline gazetteer,         (OSRM, 1 call,        (stations within the corridor get a
    Nominatim fallback)          cached 7 days)        mile marker along the route)
                                                              │
                         response + GeoJSON + map ◄── optimizer.plan_fuel_stops() (DP)
```

1. **Data prep, done once and committed.** The OPIS file only has city and state, not coordinates.
   `scripts/build_gazetteer.py` turns the public-domain **US Census Gazetteer**
   (places + county subdivisions) into `data/us_places.csv`, which has 48k US places.
   That geocodes 97% of the truck stops offline.
   The 134 unincorporated places it couldn't match (e.g. Breezewood, PA) were geocoded once with
   Nominatim (`scripts/geocode_missing_cities.py`) and saved in `data/city_overrides.csv`.
   `manage.py load_fuel_prices` stores **6,626 US stations** in SQLite. Canadian rows are skipped,
   and duplicate OPIS ids are merged, keeping the lowest price.
2. **Locations.** Input is resolved in this order:
   * a `lat,lng` pair is used as is;
   * a `City, ST` is looked up in the same offline gazetteer, with **no API call**;
   * anything else (a street address or ZIP) goes to Nominatim, which is one call, cached.
3. **Route.** The public **OSRM** server (OpenStreetMap data, free, no key) is called once for the full
   geometry. The result is cached in Django's file cache, keyed by the coordinates.
4. **Stations near the route.** The route is resampled to a point every 0.5 mile.
   A grid hash with `searchsorted` keeps the work small:
   only stations in the 3×3 nearby cells are compared, by haversine distance, never all-pairs.
   Each station within the corridor gets its mile along the route.
   The stations live in memory as NumPy arrays and are loaded once per process.
5. **Departure fill-up.** With an empty tank, the cheapest station within 25 miles of the start
   is used as mile 0. If there is none within 25 miles, the nearest station is used, with a warning.
6. **Optimiser (`routing/optimizer.py`).** This is the "gas station problem" on a fixed route.
   * State: the cheapest cost to be at station *i* holding *f* fuel, with fuel measured in steps of 0.1 mile.
     Driving past a station without buying costs nothing, so only consecutive stations need transitions.
   * Buying up to level *f′* costs `min_{f≤f′}(cost[f] − f·p) + f′·p + penalty`.
     That minimum is a running prefix minimum (`np.minimum.accumulate`), so each station takes
     O(levels) vectorised work. A cross-country trip takes about 40 ms.
   * Backtracking recovers how many gallons to buy at each stop.
     It buys only what is needed, so the truck arrives at the destination empty.
   * The tests run 40 random routes and check that the DP with `stop_penalty=0` costs the same as the
     classic greedy algorithm (buy just enough to reach a cheaper station, otherwise fill up).
     The greedy is provably optimal for that problem.

**Why a stop penalty?** The pure cheapest plan takes 19 stops from New York to Los Angeles.
Some of those stops buy 1 gallon to save 0.6 cents per gallon.
With the default $5 per stop, the plan drops to **7 stops** and costs **$7.69 more** ($860.20 against $852.51).
The penalty affects only which stops are chosen. It is never added to `total_fuel_cost`.

## Sample results (default settings)

| trip | miles | stops | fuel cost |
|---|---|---|---|
| New York, NY → Los Angeles, CA | 2,811 | 7 | $860.20 |
| Seattle, WA → Miami, FL | 3,303 | 9 | $1,033.89 |
| Boston, MA → Denver, CO | 1,982 | 5 | $616.68 |
| Chicago, IL → Indianapolis, IN | 181 | 1 | $55.49 |

Timings measured locally:

* With the route cached, the whole request takes about 20–100 ms.
* A cold request adds the OSRM call, about 0.4–1.5 s for these trips.
* A street address adds one Nominatim call.

## Assumptions and limitations

* **Station locations are approximate.** Each station sits at its city's centroid, because the source file
  has no coordinates. That is why the corridor is 10 miles wide.
  The detour to a station is not added to the miles driven.
* **The truck starts empty by default** and fills up near the start. You can change that with `start_fuel_percent`.
  Fuel left at the destination is never paid for.
* **Prices are a snapshot.** They come from the CSV, one price per station.
* **The free services have limits.** The public OSRM and Nominatim servers are demo services with fair-use limits.
  For production, point `OSRM_URL` / `NOMINATIM_URL` (env vars) at your own instances.
  The cache already keeps calls to a minimum.

## Project layout

```
config/                     Django settings (FUEL_PLANNER block), urls
routing/
  views.py, forms.py        HTTP layer: validation, error mapping, JSON + map views
  services.py               plan_trip(): resolve -> route -> corridor -> optimise -> response
  optimizer.py              DP optimiser + greedy reference (pure Python/NumPy)
  geo.py                    haversine, resampling, corridor projection, RDP simplification
  clients.py                OSRM + Nominatim clients with caching and call counting
  locations.py, gazetteer.py, geo_text.py   offline geocoding of "City, ST"
  stations.py               in-memory station index
  models.py                 FuelStation
  management/commands/load_fuel_prices.py
  templates/routing/map.html  Leaflet map
  tests/                    optimizer, geometry and API tests (OSRM mocked)
scripts/                    one-off data prep (gazetteer build, Nominatim backfill)
data/                       fuel CSV, gazetteer, overrides
```
