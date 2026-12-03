from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from events.models import City, Club, ClubRole, Division, Event, EventRole, Meeting, MeetingPlan
from events.services import registration, scheduling
from users.models import Player

PASSWORD = 'test-pass-123!'


def make_user(key, name=None, organizer=False):
    User = get_user_model()
    email = f'{key}@test.example'
    u = User.objects.create_user(username=email, email=email, password=PASSWORD)
    Player.objects.create(user=u, display_name=name or key.title(), is_organizer=organizer)
    if organizer:      # an approved organizer creates events for the pilot club
        ClubRole.objects.create(club=Club.default(), user=u, role=ClubRole.ORGANIZER)
    return u


def make_event(director, **kw):
    defaults = dict(name='Test League', kind=Event.KIND_LEAGUE, venue='Test Courts', start_date=timezone.localdate() + timedelta(days=30),
                    status=Event.STATUS_UPCOMING, registration_status=Event.REG_OPEN)
    defaults.update(kw)
    defaults.setdefault('city', City.pilot())
    return Event.objects.create(director=director, **defaults)


def make_city(name, state='TX', lat='32.776700', lng='-96.797000'):
    from django.utils.text import slugify
    return City.objects.create(name=name, state=state, slug=slugify(f'{name}-{state}'), latitude=lat, longitude=lng)


def make_club(name, city, **kw):
    from django.utils.text import slugify
    return Club.objects.create(name=name, slug=slugify(name), city=city, **kw)


def make_division(event, fmt=Division.FIXED, capacity=8, **kw):
    defaults = dict(level='intermediate', category='mixed')
    defaults.update(kw)
    return Division.objects.create(event=event, format=fmt, capacity=capacity, **defaults)


def add_teams(division, n, prefix='t'):
    entries = []
    for i in range(n):
        a = make_user(f'{prefix}{i}a', f'{prefix.upper()}{i} A')
        b = make_user(f'{prefix}{i}b', f'{prefix.upper()}{i} B')
        e, _ = registration.register(a, division, partner=b.email, by_staff=True)
        entries.append(e)
    return entries


def add_players(division, n, prefix='s'):
    entries = []
    for i in range(n):
        u = make_user(f'{prefix}{i}', f'{prefix.upper()}{i}')
        e, _ = registration.register(u, division, by_staff=True)
        entries.append(e)
    return entries


def make_meeting(event, number=1, courts=4, start=time(18), end=time(20), slot=20, rest=0, day=None, **plan):
    m = Meeting.objects.create(event=event, number=number, date=day or timezone.localdate() + timedelta(days=number), start_time=start,
                               end_time=end, courts=courts, slot_minutes=slot, rest_minutes=rest)
    scheduling.ensure_plans(m)
    if plan:
        MeetingPlan.objects.filter(meeting=m).update(**plan)
    return m


def add_role(event, user, role=EventRole.SCOREKEEPER):
    return EventRole.objects.create(event=event, user=user, role=role)
