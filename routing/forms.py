from django import forms


class TripForm(forms.Form):
    start = forms.CharField(max_length=200, help_text="'City, ST', 'lat,lng' or a US address")
    finish = forms.CharField(max_length=200)
    start_fuel_percent = forms.FloatField(
        required=False, min_value=0, max_value=100, help_text="Fuel in the tank at departure (default 0 = empty)"
    )
    corridor_miles = forms.FloatField(
        required=False, min_value=1, max_value=50, help_text="Max distance of a station from the route"
    )
    stop_penalty = forms.FloatField(
        required=False, min_value=0, max_value=500, help_text="USD per stop used to trade cost vs. number of stops"
    )
