"""Waco Regional Tennis & Fitness Center becomes the first club.

* Every existing event gets it as host club. Nothing else about the events changes:
  slugs, join codes, entries, schedules, scores and standings stay as they are.
* An event gets a venue city only when its address names "Waco, TX". The others are
  left blank for a person to review (`manage.py club_report`); a blank city only means
  the event is listed under "All public events" instead of under a city.
* Approved organizers and current event directors become organizers of the club,
  which is exactly what they could do before: create events and run their own.
  Nobody becomes club director here; that is given with `manage.py club_role`.
"""
import re

from django.db import migrations

WACO = {'slug': 'waco-tx', 'name': 'Waco', 'state': 'TX', 'latitude': '31.549333', 'longitude': '-97.146670'}
CLUB = {'slug': 'waco-regional', 'name': 'Waco Regional Tennis & Fitness Center',
        'address': '900 Lake Shore Dr, Waco, TX 76708'}
NAMES_WACO = re.compile(r'(^|,)\s*waco\s*,\s*tx\b')


def forward(apps, schema_editor):
    City = apps.get_model('events', 'City')
    Club = apps.get_model('events', 'Club')
    ClubRole = apps.get_model('events', 'ClubRole')
    Event = apps.get_model('events', 'Event')
    Player = apps.get_model('users', 'Player')

    waco, _ = City.objects.get_or_create(slug=WACO['slug'], defaults={k: v for k, v in WACO.items() if k != 'slug'})
    club, _ = Club.objects.get_or_create(slug=CLUB['slug'], defaults={
        'name': CLUB['name'], 'address': CLUB['address'], 'city': waco})

    # queryset.update: the model's save() guard is not involved and nothing else is touched.
    Event.objects.filter(host_club__isnull=True).update(host_club=club)
    for pk, address in Event.objects.filter(city__isnull=True).values_list('pk', 'address'):
        if NAMES_WACO.search(' '.join((address or '').split()).casefold()):
            Event.objects.filter(pk=pk).update(city=waco)

    people = set(Player.objects.filter(is_organizer=True).values_list('user_id', flat=True))
    people |= set(Event.objects.values_list('director_id', flat=True))
    for user_id in people:
        ClubRole.objects.get_or_create(club=club, user_id=user_id, defaults={'role': 'organizer'})


def backward(apps, schema_editor):
    Event = apps.get_model('events', 'Event')
    Event.objects.update(host_club=None, city=None)
    apps.get_model('events', 'ClubRole').objects.filter(club__slug=CLUB['slug']).delete()
    apps.get_model('events', 'Club').objects.filter(slug=CLUB['slug']).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('events', '0012_clubs_and_venue_cities'),
        ('users', '0004_login_attempt'),
    ]

    operations = [migrations.RunPython(forward, backward)]
