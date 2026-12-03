"""Finding events by place, and public club pages.

Area: the city a visitor browses (see areas.py). Clubs: who hosts events. A club
page lists the public events that club hosts, wherever they are played. A venue
name never links an event to a club: two clubs can share a facility.
"""
import io
from urllib.parse import quote

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from users.views import safe_next

from . import areas
from .models import City, Club, ClubFollow, Division, Event
from .services import cards

LISTED = Q(visibility=Event.VIS_PUBLIC) & ~Q(status=Event.STATUS_DRAFT)


def _chooser(nxt, **flags):
    query = '&'.join([f'{k}=1' for k, on in flags.items() if on] + [f'next={quote(nxt)}'])
    return f"{reverse('events:area')}?{query}"


def area_choose(request):
    """Choose a city, or all public events. Saving stores only that choice."""
    nxt = safe_next(request) or reverse('events:home')
    if request.method == 'POST':
        chosen = areas.choice(request.POST.get('area'))
        if chosen is None:
            messages.error(request, 'Choose one of the cities listed.')
            return redirect(_chooser(nxt))
        return areas.remember(redirect(nxt), chosen)
    cities = list(City.objects.filter(is_active=True))
    listed = Event.objects.filter(visibility=Event.VIS_PUBLIC, status__in=[Event.STATUS_UPCOMING, Event.STATUS_LIVE],
                                  city__in=cities).prefetch_related('meetings')
    for city in cities:          # the same events the city's Discover lists: not those whose last day has passed
        city.listed = sum(1 for e in listed if e.city_id == city.pk and (not e.has_ended or e.is_live_now))
    return render(request, 'events/area.html', {
        'cities': cities,
        'area': areas.current(request), 'next': nxt,
        'outside': request.GET.get('outside') == '1', 'unavailable': request.GET.get('unavailable') == '1'})


@require_POST
def area_locate(request):
    """Nearest city we serve to the coordinates the browser sent. The coordinates are not kept."""
    nxt = safe_next(request) or reverse('events:home')
    point = areas.coordinates(request.POST)
    if point is None:
        return redirect(_chooser(nxt, unavailable=True))
    city, _ = areas.nearest(*point)
    if city is None:                       # outside the supported area: keep the current choice
        return redirect(_chooser(nxt, outside=True))
    messages.success(request, f'Showing events near {city.label}.')
    return areas.remember(redirect(nxt), areas.Area(city))


def clubs(request):
    """Find a club by name or city."""
    q = ' '.join(request.GET.get('q', '').split())[:60]
    found = Club.objects.filter(is_active=True).select_related('city').annotate(
        listed=Count('events', filter=Q(events__visibility=Event.VIS_PUBLIC,
                                        events__status__in=[Event.STATUS_UPCOMING, Event.STATUS_LIVE])))
    if q:
        found = found.filter(Q(name__icontains=q) | Q(city__name__icontains=q))
    return render(request, 'events/clubs.html', {'clubs': found, 'q': q})


def club_url(request, club):
    return request.build_absolute_uri(club.get_absolute_url())


def club_detail(request, slug):
    club = get_object_or_404(Club.objects.select_related('city'), slug=slug, is_active=True)
    hosted = (Event.objects.filter(LISTED, host_club=club)          # hosted here, wherever it is played
              .order_by('start_date', 'name').select_related('sport', 'host_club', 'city')
              .prefetch_related(Prefetch('divisions', queryset=Division.objects.with_spots()), 'meetings'))
    current = [e for e in hosted if not e.has_ended or e.is_live_now]
    follow = (ClubFollow.objects.filter(user=request.user, club=club).first()
              if request.user.is_authenticated else None)
    return render(request, 'events/club.html', {
        'club': club, 'groups': cards.by_date(cards.build(current, request.user)), 'follow': follow,
        'club_url': club_url(request, club), 'past_count': len(hosted) - len(current)})


def club_qr(request, slug):
    club = get_object_or_404(Club, slug=slug, is_active=True)
    svg = io.BytesIO()
    segno.make(club_url(request, club), error='m').save(svg, kind='svg', scale=6, dark='#0f1f3d', light='#ffffff')
    resp = HttpResponse(svg.getvalue(), content_type='image/svg+xml')
    resp['Cache-Control'] = 'public, max-age=3600'
    return resp


@require_POST
@login_required
def club_follow(request, slug):
    """Follow, unfollow, or make it the home club. Following grants no access to anything."""
    club = get_object_or_404(Club, slug=slug, is_active=True)
    action, user = request.POST.get('action'), request.user
    with transaction.atomic():
        if action == 'unfollow':
            ClubFollow.objects.filter(user=user, club=club).delete()
            messages.info(request, f'You no longer follow {club.name}.')
        elif action in ('follow', 'home'):
            follow, _ = ClubFollow.objects.get_or_create(user=user, club=club)
            if action == 'home':
                ClubFollow.objects.filter(user=user, is_home=True).exclude(pk=follow.pk).update(is_home=False)
                ClubFollow.objects.filter(pk=follow.pk).update(is_home=True)
                messages.success(request, f'{club.name} is your home club.')
            else:
                messages.success(request, f'You follow {club.name}.')
        elif action == 'unhome':
            ClubFollow.objects.filter(user=user, club=club).update(is_home=False)
            messages.info(request, f'{club.name} is no longer your home club.')
    return redirect(club)
