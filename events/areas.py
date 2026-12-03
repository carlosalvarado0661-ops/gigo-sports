"""Which area the visitor is browsing: one city we serve, or all public events.

Like the sport, the choice is a plain cookie so it survives logging out and
needs no account. Only the chosen city's slug (or "all") is stored. "Use my
location" sends coordinates once, in a POST body; the server picks the nearest
city we serve and keeps nothing else. Discover filters by the city of each
event's venue. My Events, event links, codes and QR codes ignore the area.
"""
import math
from dataclasses import dataclass

from django.conf import settings

from .models import City

COOKIE = 'gigo_city'
ALL = 'all'
NEAR_KM = 150          # farther than this from every city we serve: "outside the supported area"


@dataclass
class Area:
    city: City | None          # None: all public events

    @property
    def is_all(self):
        return self.city is None

    @property
    def label(self):
        return 'All public events' if self.city is None else f'Near {self.city.label}'

    @property
    def value(self):
        return ALL if self.city is None else self.city.slug

    def filter(self, events):
        """Events whose venue is in this area."""
        return events if self.city is None else events.filter(city=self.city)


def default_city():
    cities = City.objects.filter(is_active=True)
    return cities.filter(slug=settings.GIGO_DEFAULT_CITY).first() or cities.first()


def current(request):
    """The remembered area, or the pilot city for a first visit."""
    if not hasattr(request, 'area'):
        value = request.COOKIES.get(COOKIE)
        if value == ALL:
            request.area = Area(None)
        else:
            city = City.objects.filter(slug=value, is_active=True).first() if value else None
            request.area = Area(city or default_city())
    return request.area


def choice(value):
    """The Area a submitted value names, or None when it names nothing we serve."""
    if value == ALL:
        return Area(None)
    city = City.objects.filter(slug=value or '', is_active=True).first()
    return Area(city) if city else None


def remember(response, area):
    response.set_cookie(COOKIE, area.value, max_age=365 * 24 * 3600, samesite='Lax', httponly=True)
    return response


def distance_km(lat1, lng1, lat2, lng2):
    """Great-circle distance (haversine); plenty for choosing a city."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(a))


def nearest(lat, lng):
    """(city, km) for the nearest city we serve within NEAR_KM, or (None, km to the nearest)."""
    best, best_km = None, None
    for city in City.objects.filter(is_active=True):
        km = distance_km(lat, lng, float(city.latitude), float(city.longitude))
        if best_km is None or km < best_km:
            best, best_km = city, km
    if best is None or best_km > NEAR_KM:
        return None, best_km
    return best, best_km


def coordinates(data):
    """(lat, lng) from a form post, or None when they are missing or impossible."""
    try:
        lat, lng = float(data.get('lat', '')), float(data.get('lng', ''))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or math.isnan(lat) or math.isnan(lng):
        return None
    return lat, lng
