"""One-off: geocode the (city, state) pairs from the fuel CSV that the Census gazetteer
does not know (mostly unincorporated places such as Breezewood, PA) using OpenStreetMap
Nominatim, respecting its 1 request/second policy. Results are appended to
data/city_overrides.csv, which is committed, so the app itself never needs this step.

Usage: python scripts/geocode_missing_cities.py
"""
import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from routing.geo_text import US_STATES, place_key  # noqa: E402

GAZ = ROOT / "data" / "us_places.csv"
OVR = ROOT / "data" / "city_overrides.csv"
FUEL = ROOT / "data" / "fuel-prices-for-be-assessment.csv"


def main() -> None:
    known = {(r["state"], r["name"]) for r in csv.DictReader(open(GAZ, encoding="utf-8"))}
    done = {}
    if OVR.exists():
        done = {(r["state"], r["name"]): r for r in csv.DictReader(open(OVR, encoding="utf-8"))}
    todo = {}
    for r in csv.DictReader(open(FUEL, encoding="utf-8")):
        st, city = r["State"].strip(), r["City"].strip()
        key = (st, place_key(city))
        if st in US_STATES and key not in known and key not in done:
            todo[key] = city
    print(f"{len(todo)} cities to geocode")
    new_file = not OVR.exists()
    with open(OVR, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new_file:
            w.writerow(["state", "name", "lat", "lng", "source"])
        for (st, key), city in sorted(todo.items()):
            q = urllib.parse.urlencode(
                {"city": city, "state": US_STATES[st], "country": "USA", "format": "json", "limit": 1}
            )
            req = urllib.request.Request(
                f"https://nominatim.openstreetmap.org/search?{q}",
                headers={"User-Agent": "fuel-route-planner-dataprep/1.0"},
            )
            try:
                res = json.load(urllib.request.urlopen(req, timeout=20))
            except Exception as exc:  # network hiccup: leave it for the next run
                print("error", city, st, exc)
                res = None
            if res:
                w.writerow([st, key, f"{float(res[0]['lat']):.6f}", f"{float(res[0]['lon']):.6f}", "nominatim"])
                print("ok  ", city, st)
            elif res is not None:
                print("miss", city, st)
            fh.flush()
            time.sleep(1.1)


if __name__ == "__main__":
    main()
