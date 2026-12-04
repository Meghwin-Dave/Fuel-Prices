"""Offline place lookup: (city, state) -> (lat, lng).

Built from the US Census Gazetteer (data/us_places.csv) plus a small committed
override file for unincorporated places (data/city_overrides.csv). Loaded once per
process (~52k entries), after which every lookup is a dict access.
"""
import csv
from functools import lru_cache

from django.conf import settings

from .geo_text import place_key


@lru_cache(maxsize=1)
def _places() -> dict[tuple[str, str], tuple[float, float, str]]:
    data_dir = settings.BASE_DIR / "data"
    table: dict[tuple[str, str], tuple[float, float, str]] = {}
    with open(data_dir / "us_places.csv", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            table[(row["state"], row["name"])] = (float(row["lat"]), float(row["lng"]), "gazetteer")
    overrides = data_dir / "city_overrides.csv"
    if overrides.exists():
        with open(overrides, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                table[(row["state"], row["name"])] = (float(row["lat"]), float(row["lng"]), "override")
    return table


def lookup(city: str, state: str) -> tuple[float, float, str] | None:
    """Return (lat, lng, source) or None. `state` must be a 2-letter USPS code."""
    return _places().get((state.upper(), place_key(city)))
