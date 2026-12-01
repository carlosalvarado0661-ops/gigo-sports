"""Which sport the visitor is looking at.

The choice is kept in a plain cookie (not the session) so it survives logging
out, and event pages always show their own event's sport.
"""
from .models import Sport

COOKIE = 'gigo_sport'


def remember(response, sport):
    response.set_cookie(COOKIE, sport.slug, max_age=365 * 24 * 3600, samesite='Lax', httponly=True)
    return response


def chosen(request):
    """The remembered sport, if it is still offered."""
    slug = request.COOKIES.get(COOKIE)
    return Sport.objects.filter(slug=slug, is_active=True).first() if slug else None


def current(request):
    if not hasattr(request, 'current_sport'):
        request.current_sport = chosen(request)
    return request.current_sport


def current_or_only(request):
    sport = current(request)
    if sport is None:
        active = list(Sport.objects.filter(is_active=True)[:2])
        if len(active) == 1:
            sport = request.current_sport = active[0]
    return sport
