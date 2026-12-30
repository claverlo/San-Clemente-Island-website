"""The island map only opens for people on San Clemente Island (or just off its coast).

The visitor taps "Check my location", their browser shares where they are, and if they're close enough
they get a map pass in their session for PASS_HOURS. Their location is checked once and never saved.
A signed-in member who passes once is allowed on all their devices for MEMBER_PASS_DAYS (handy for
laptops, which can't find their location on Starlink). Staff accounts can always open the map. Everything else on the site stays open to everyone.
"""
import json
import math
import time
from datetime import timedelta

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from community.limits import allow, client_ip

# The island's spine (latitude, longitude): north-west tip down to the airfield area, then to its two south points.
ISLAND_SPINE = [
    ((33.035, -118.600), (32.905, -118.470)),  # Northwest Harbor to mid-island
    ((32.905, -118.470), (32.800, -118.425)),  # mid-island to China Point
    ((32.905, -118.470), (32.819, -118.351)),  # mid-island to Pyramid Head
]
# The island is up to about 4 miles wide, so 4 miles from its spine is roughly 2 miles off the coast.
DEFAULT_ALLOWED_MILES = 4.0
PASS_HOURS = 12
MEMBER_PASS_DAYS = 30  # a signed-in member who checks once on their phone can open the map on any device
SESSION_KEY = "map_island_pass_until"

# Paths under /map/ that stay open: the map's own files, the staff sign-in, and the location check itself.
OPEN_PATHS = ("/map/assets/", "/map/favicon.svg", "/map/icons.svg", "/map/api/admin/", "/map/check-location/")
MILES_PER_DEGREE_LAT = 69.05


def _xy(lat, lng):
    """Flat miles near the island (good enough over a few dozen miles)."""
    return lng * MILES_PER_DEGREE_LAT * math.cos(math.radians(32.9)), lat * MILES_PER_DEGREE_LAT


def miles_from_island(lat, lng):
    px, py = _xy(lat, lng)
    best = float("inf")
    for a, b in ISLAND_SPINE:
        ax, ay = _xy(*a)
        bx, by = _xy(*b)
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def is_near_island(lat, lng):
    return miles_from_island(lat, lng) <= getattr(settings, "MAP_ALLOWED_MILES", DEFAULT_ALLOWED_MILES)


def has_map_pass(request):
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        if user.is_staff:
            return True
        until = getattr(getattr(user, "profile", None), "map_pass_until", None)
        if until and until > timezone.now():
            return True
    return time.time() < float(request.session.get(SESSION_KEY, 0) or 0)


class MapGeofenceMiddleware:
    """Shows the "island only" page (or a 403 for the map's data) to anyone without a map pass."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith("/map/") and not path.startswith(OPEN_PATHS) and not has_map_pass(request):
            if path.startswith("/map/api/"):
                return JsonResponse({"detail": "The island map is only available on San Clemente Island."}, status=403)
            return render(request, "mapapi/island_only.html")
        return self.get_response(request)


@require_POST
def check_location(request):
    if not allow("map-location", client_ip(request)):
        return JsonResponse({"ok": False, "message": "Too many tries. Please wait a bit and try again."}, status=429)
    try:
        data = json.loads(request.body or b"{}")
        lat, lng = float(data["lat"]), float(data["lng"])
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "message": "We couldn't read your location. Please try again."}, status=400)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return JsonResponse({"ok": False, "message": "We couldn't read your location. Please try again."}, status=400)
    if is_near_island(lat, lng):
        request.session[SESSION_KEY] = time.time() + PASS_HOURS * 3600
        profile = getattr(request.user, "profile", None) if request.user.is_authenticated else None
        if profile is not None:
            profile.map_pass_until = timezone.now() + timedelta(days=MEMBER_PASS_DAYS)
            profile.save(update_fields=["map_pass_until"])
        return JsonResponse({"ok": True})
    miles = miles_from_island(lat, lng)
    return JsonResponse({"ok": False, "message": f"You look to be about {max(1, round(miles))} miles from San Clemente Island. "
                                                 "The map only opens on the island."})
