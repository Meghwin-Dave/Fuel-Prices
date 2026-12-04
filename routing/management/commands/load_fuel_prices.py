import csv
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routing import gazetteer
from routing.geo_text import US_STATES
from routing.models import FuelStation
from routing.stations import reset_index


class Command(BaseCommand):
    help = (
        "Load the OPIS fuel price CSV into the database, geocoding every truck stop "
        "offline from its city/state. Non-US rows (Canadian provinces) are skipped. "
        "Rows sharing an OPIS id are merged, keeping the lowest price."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "csv_path",
            nargs="?",
            default=str(settings.BASE_DIR / "data" / "fuel-prices-for-be-assessment.csv"),
        )

    def handle(self, csv_path, **options):
        path = Path(csv_path)
        if not path.exists():
            raise CommandError(f"File not found: {path}")

        stations: dict[int, FuelStation] = {}
        skipped_non_us = 0
        unresolved: set[tuple[str, str]] = set()
        with open(path, encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                state = row["State"].strip().upper()
                city = row["City"].strip()
                if state not in US_STATES:
                    skipped_non_us += 1
                    continue
                hit = gazetteer.lookup(city, state)
                if hit is None:
                    unresolved.add((city, state))
                    continue
                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"].strip())
                existing = stations.get(opis_id)
                if existing is not None and existing.retail_price <= price:
                    continue
                lat, lng, source = hit
                stations[opis_id] = FuelStation(
                    opis_id=opis_id,
                    name=row["Truckstop Name"].strip(),
                    address=row["Address"].strip(),
                    city=city,
                    state=state,
                    rack_id=int(row["Rack ID"]) if row["Rack ID"].strip() else None,
                    retail_price=price,
                    latitude=lat,
                    longitude=lng,
                    geocode_source=source,
                )

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations.values(), batch_size=1000)
        reset_index()

        self.stdout.write(self.style.SUCCESS(f"Loaded {len(stations)} US fuel stations."))
        self.stdout.write(f"Skipped {skipped_non_us} non-US rows.")
        if unresolved:
            self.stdout.write(
                self.style.WARNING(
                    f"{len(unresolved)} city/state pairs could not be geocoded and were skipped: "
                    + "; ".join(f"{c}, {s}" for c, s in sorted(unresolved))
                )
            )
