import json
from urllib.parse import urlencode

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .clients import ExternalServiceError, NoRouteError
from .forms import TripForm
from .locations import LocationError
from .services import TripPlanningError, TripRequest, plan_trip


def _error(status: int, code: str, message, **extra) -> JsonResponse:
    return JsonResponse({"error": {"code": code, "message": message, **extra}}, status=status)


def _run(form: TripForm):
    """Validate + plan. Returns (result, None) or (None, (status, code, message, extra))."""
    if not form.is_valid():
        return None, (400, "invalid_input", "Invalid parameters.", {"fields": form.errors.get_json_data()})
    data = form.cleaned_data
    req = TripRequest(
        start=data["start"],
        finish=data["finish"],
        start_fuel_percent=data.get("start_fuel_percent") or 0.0,
        corridor_miles=data.get("corridor_miles"),
        stop_penalty=data.get("stop_penalty"),
    )
    try:
        return plan_trip(req), None
    except LocationError as exc:
        return None, (400, "location_not_found", str(exc), {})
    except (NoRouteError, TripPlanningError) as exc:
        return None, (422, "no_plan", str(exc), {})
    except ExternalServiceError as exc:
        return None, (502, "upstream_error", str(exc), {})


@method_decorator(csrf_exempt, name="dispatch")
class RoutePlanView(View):
    """GET /api/route/?start=...&finish=...   or   POST /api/route/ with a JSON body."""

    def get(self, request):
        return self._respond(request, TripForm(request.GET))

    def post(self, request):
        try:
            body = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            return _error(400, "invalid_json", "Request body must be valid JSON.")
        if not isinstance(body, dict):
            return _error(400, "invalid_json", "Request body must be a JSON object.")
        return self._respond(request, TripForm(body))

    def _respond(self, request, form):
        result, err = _run(form)
        if err:
            status, code, message, extra = err
            return _error(status, code, message, **extra)
        params = {k: v for k, v in form.cleaned_data.items() if v not in (None, "")}
        result["map_url"] = request.build_absolute_uri(f"{reverse('route-map')}?{urlencode(params)}")
        return JsonResponse(result, json_dumps_params={"ensure_ascii": False})


class RouteMapView(View):
    """GET /map/?start=...&finish=...  An HTML (Leaflet) map of the same plan.

    Served from the route cache, so opening the map_url does not call OSRM again.
    """

    def get(self, request):
        form = TripForm(request.GET or None)
        context = {"form": form, "result": None, "error": None}
        if request.GET:
            result, err = _run(form)
            if err:
                context["error"] = err[2]
            else:
                context["result"] = result
        return render(request, "routing/map.html", context)
