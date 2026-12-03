"""Add a Dallas demo club and fresh upcoming events to the clubs demo copy (see demo_clubs.py).

It runs only on demo-clubs.sqlite3, so your real database never gets demo events.
Running it again changes nothing: everything is created once, by slug or email.

Adds:
* Waco Winter Classic: hosted by Waco Regional, three days from now, open for
  registration, with a published schedule. player@example.com has a match in it.
* Dallas Demo Pickleball Club (Dallas, TX) with its own director, a public
  tournament and a private one. Both are fictional demo data.
* director@example.com becomes director of the Waco club (in this copy only).
"""
from datetime import time, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from events.management.commands.seed_demo import Command as Seed
from events.models import City, Club, ClubRole, Division, Event, Meeting, MeetingPlan
from events.services import registration, scheduling

DEMO_DB = 'demo-clubs.sqlite3'


class Command(BaseCommand):
    help = 'Add a Dallas demo club and an upcoming published Waco tournament to the clubs demo copy.'

    def handle(self, *args, **opts):
        if Path(settings.DATABASES['default']['NAME']).name != DEMO_DB:
            raise CommandError(f'This only runs on {DEMO_DB}. Start it with: python demo_clubs.py')
        with transaction.atomic():
            self._build()
        self.stdout.write(self.style.SUCCESS('Clubs demo data is ready.'))

    def _user(self, key, name, organizer=False):
        return Seed()._user(key, name, organizer=organizer)

    def _event(self, slug, **fields):
        event = Event.objects.filter(slug=slug).first()
        if event:
            return event, False
        return Event.objects.create(slug=slug, **fields), True

    def _session(self, event, start_in_days):
        meeting = Meeting.objects.create(event=event, number=1, date=timezone.localdate() + timedelta(days=start_in_days),
                                         start_time=time(9), end_time=time(12), courts=4, slot_minutes=20, rest_minutes=0)
        scheduling.ensure_plans(meeting)
        MeetingPlan.objects.filter(meeting=meeting).update(matches_per_entry=3)
        scheduling.generate_meeting(meeting)
        scheduling.publish_meeting(meeting)
        return meeting

    def _build(self):
        today = timezone.localdate()
        waco_city, waco = City.pilot(), Club.default()
        dallas_city, _ = City.objects.get_or_create(slug='dallas-tx', defaults={
            'name': 'Dallas', 'state': 'TX', 'latitude': '32.776700', 'longitude': '-96.797000'})
        dallas, _ = Club.objects.get_or_create(slug='dallas-demo', defaults={
            'name': 'Dallas Demo Pickleball Club', 'city': dallas_city, 'address': '100 Demo St, Dallas, TX 75201',
            'about': 'A fictional second club for the demo.'})

        dana = self._user('director', 'Dana Whitfield', organizer=True)
        ClubRole.objects.update_or_create(club=waco, user=dana, defaults={'role': ClubRole.DIRECTOR})
        drew = self._user('dallas.director', 'Drew Barlow', organizer=True)
        ClubRole.objects.update_or_create(club=dallas, user=drew, defaults={'role': ClubRole.DIRECTOR})
        pat = self._user('player', 'Pat Okafor')
        players = [self._seeded(f'p{i:02d}') for i in range(1, 13)]

        classic, new = self._event('waco-winter-classic', name='Waco Winter Classic', kind=Event.KIND_TOURNAMENT,
                                   host_club=waco, venue='Waco Regional Tennis & Fitness Center',
                                   address='900 Lake Shore Dr, Waco, TX 76708', city=waco_city, director=dana,
                                   start_date=today + timedelta(days=3), description='A morning scramble for everyone.')
        if new:
            social = Division.objects.create(event=classic, level='intermediate', category='mixed',
                                             format=Division.SCRAMBLE, capacity=16)
            Division.objects.create(event=classic, level='advanced', category='mixed', format=Division.FIXED, capacity=8,
                                    eligibility_note='One woman and one man, both rated 4.0 or higher')
            for user in [pat] + players[:7]:
                registration.register(user, social, by_staff=True)
            self._session(classic, 3)

        holiday, new = self._event('dallas-holiday-open', name='Dallas Holiday Open', kind=Event.KIND_TOURNAMENT,
                                   host_club=dallas, venue='Dallas Demo Courts', address='100 Demo St, Dallas, TX 75201',
                                   city=dallas_city, director=drew, start_date=today + timedelta(days=5))
        if new:
            div = Division.objects.create(event=holiday, level='intermediate', category='mixed', format=Division.SCRAMBLE,
                                          capacity=12)
            for user in players[7:10]:
                registration.register(user, div, by_staff=True)

        ladder, new = self._event('dallas-members-ladder', name='Dallas Members Ladder', kind=Event.KIND_TOURNAMENT,
                                  host_club=dallas, venue='Dallas Demo Courts', address='100 Demo St, Dallas, TX 75201',
                                  city=dallas_city, director=drew, visibility=Event.VIS_PRIVATE,
                                  start_date=today + timedelta(days=6))
        if new:
            div = Division.objects.create(event=ladder, level='advanced', category='mixed', format=Division.SCRAMBLE,
                                          capacity=8)
            for user in players[10:12]:
                registration.register(user, div, by_staff=True)

    def _seeded(self, key):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.filter(email=f'{key}@example.com').first()
        return user or self._user(key, f'Demo {key.upper()}')
