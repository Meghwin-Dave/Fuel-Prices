from django.db import models


class FuelStation(models.Model):
    """A truck stop from the OPIS price file, geocoded to its city's centroid."""

    class GeocodeSource(models.TextChoices):
        GAZETTEER = "gazetteer", "US Census Gazetteer"
        OVERRIDE = "override", "Nominatim (one-off, committed)"

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=80)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.PositiveIntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=9, decimal_places=6, help_text="USD per gallon")
    latitude = models.FloatField()
    longitude = models.FloatField()
    geocode_source = models.CharField(max_length=16, choices=GeocodeSource.choices)

    class Meta:
        ordering = ["opis_id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) ${self.retail_price:.3f}"
