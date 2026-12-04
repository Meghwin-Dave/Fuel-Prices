"""Build data/us_places.csv from the US Census Gazetteer files (public domain).

Usage:
    python scripts/build_gazetteer.py <2024_Gaz_place_national.txt> <2024_Gaz_cousubs_national.txt>

Download from https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html
Output columns: state,name,lat,lng  (name is a match key, see routing.geo_text.place_key()).
Incorporated places / CDPs win over county subdivisions when both exist.
"""
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from routing.geo_text import place_key  # noqa: E402

SUFFIX_RE = re.compile(
    r"\s+(city and borough|consolidated government \(balance\)|unified government \(balance\)|"
    r"metropolitan government \(balance\)|metro government \(balance\)|\(balance\)|"
    r"city|town|village|borough|cdp|ccd|municipality|township|plantation|charter township|"
    r"comunidad|zona urbana|gore|grant|location|purchase|unorganized territory|precinct|district)$",
    re.IGNORECASE,
)


def strip_suffix(name: str) -> str:
    name = re.sub(r"\s*\(balance\)$", "", name)
    return SUFFIX_RE.sub("", name, count=1).strip()


def aliases(raw: str) -> list[str]:
    """'Nashville-Davidson metropolitan government (balance)' -> ['NASHVILLE DAVIDSON', 'NASHVILLE']"""
    base = strip_suffix(raw)
    names = [base]
    if "-" in base:
        names.append(base.split("-")[0])
    if base.startswith("Urban "):  # 'Urban Honolulu CDP' is how the Census names Honolulu
        names.append(base[len("Urban ") :])
    return [n for n in (place_key(x) for x in names) if n]


def main(place_path: str, cousub_path: str) -> None:
    out: dict[tuple[str, str], tuple[float, float]] = {}
    for path in (place_path, cousub_path):
        with open(path, encoding="utf-8") as fh:
            reader = csv.reader(fh, delimiter="\t")
            header = [h.strip() for h in next(reader)]
            idx = {h: i for i, h in enumerate(header)}
            for row in reader:
                state = row[idx["USPS"]].strip()
                coords = (float(row[idx["INTPTLAT"]]), float(row[idx["INTPTLONG"]]))
                for name in aliases(row[idx["NAME"]].strip()):
                    # first writer wins: places are read before county subdivisions
                    out.setdefault((state, name), coords)
    dest = ROOT / "data" / "us_places.csv"
    with open(dest, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["state", "name", "lat", "lng"])
        for (state, name), (lat, lng) in sorted(out.items()):
            w.writerow([state, name, f"{lat:.6f}", f"{lng:.6f}"])
    print(f"wrote {len(out)} places to {dest}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
