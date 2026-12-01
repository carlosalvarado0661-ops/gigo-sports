"""Create repeatable, fictional demo data.

    python manage.py seed_demo           # create (refuses to duplicate)
    python manage.py seed_demo --reset   # delete the demo events and recreate them

All demo accounts use @example.com addresses and the same password.
"""
import random
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from events.models import Division, Event, EventRole, Match, Meeting, MeetingPlan
from events.services import playoffs, registration, scheduling, scoring
from users.models import Player

PASSWORD = 'PickleDemo!2026'
DEMO_DOMAIN = '@example.com'

STAFF = [
    ('director', 'Dana Whitfield', True),
    ('coadmin', 'Corey Malone', False),
    ('scorekeeper', 'Skylar Ortiz', False),
    ('spectator', 'Sam Lindqvist', False),
    ('player', 'Pat Okafor', False),
]
PLAYER_NAMES = [
    'Avery Hollis', 'Jordan Pike', 'Riley Chen', 'Morgan Diaz', 'Casey Brandt', 'Quinn Adler',
    'Jamie Rourke', 'Taylor Voss', 'Drew Kimura', 'Reese Calder', 'Logan Ferris', 'Harper Sato',
    'Rowan Ellis', 'Emerson Hale', 'Finley Moss', 'Sage Navarro', 'Blake Cormier', 'Jesse Wynn',
    'Parker Lund', 'Kendall Ames', 'Micah Stroud', 'Ari Delgado', 'Dakota Reyes', 'Lane Petrov',
]
DEMO_EMAILS = [key + DEMO_DOMAIN for key, _, _ in STAFF] + [f'admin{DEMO_DOMAIN}'] + [
    f'p{i:02d}{DEMO_DOMAIN}' for i in range(1, len(PLAYER_NAMES) + 1)]
DEMO_EVENTS = ['Riverside Tuesday League', 'Saturday Scramble Social', 'Fall Classic Doubles', 'Harvest Cup',
               'Members Night Scramble']
PRIVATE_CODE = 'MEMB26'


class Command(BaseCommand):
    help = 'Create fictional demo data for the pickleball app.'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='Delete the existing demo events first.')

    def handle(self, *args, **opts):
        User = get_user_model()
        demo_users = User.objects.filter(email__in=DEMO_EMAILS)
        exists = demo_users.exists()
        if exists and not opts['reset']:
            self.stdout.write(self.style.WARNING('Demo data already exists. Use --reset to recreate it.'))
            return
        with transaction.atomic():      # a failed reset leaves the old demo in place
            if exists:
                self._reset(demo_users)
            self._create()
        self.stdout.write(self.style.SUCCESS('Demo data created.'))
        self.stdout.write(f'All demo accounts use the password: {PASSWORD}')
        for key, name, _ in STAFF:
            self.stdout.write(f'  {key + DEMO_DOMAIN:28} {name}')
        self.stdout.write(f'  admin{DEMO_DOMAIN:23} superuser for /admin/ (fallback only)')
        self.stdout.write(f'  p01{DEMO_DOMAIN} to p24{DEMO_DOMAIN}  fictional players')

    # ------------------------------------------------------------------
    def _reset(self, demo_users):
        """Delete the demo events and unused demo accounts. Anything else is kept.

        Events made while signed in as a demo organizer, and demo players who
        take part in other events, stay as they are.
        """
        for e in Event.objects.filter(director__in=demo_users).filter(
                Q(name__in=DEMO_EVENTS) | Q(join_code=PRIVATE_CODE)):
            Division.objects.filter(event=e).update(champion=None)
            Match.objects.filter(event=e).delete()
            e.delete()
        kept = set(demo_users.filter(Q(directed_events__isnull=False) | Q(entries_as_p1__isnull=False)
                                     | Q(entries_as_p2__isnull=False) | Q(lineups__isnull=False)
                                     | Q(event_roles__isnull=False)).values_list('pk', flat=True))
        demo_users.exclude(pk__in=kept).delete()
        self.stdout.write('Previous demo events removed.' + (
            f' {len(kept)} demo account(s) kept because other events use them.' if kept else ''))

    def _user(self, key, name, organizer=False, superuser=False):
        User = get_user_model()
        email = key + DEMO_DOMAIN
        u = User.objects.filter(email=email).first() or User(username=email, email=email)
        u.first_name, u.last_name = name.split()[0], name.split()[-1]
        u.is_staff = u.is_superuser = superuser
        u.is_active = True
        u.set_password(PASSWORD)
        u.save()
        Player.objects.update_or_create(user=u, defaults={
            'display_name': name, 'is_organizer': organizer,
            'skill_level': random.Random(key).choice(['beginner', 'intermediate', 'advanced'])})
        return u

    def _score_all(self, matches, director, rng):
        for m in matches:
            loser = rng.randint(2, 9)
            if rng.random() < 0.5:
                scoring.record_score(m, director, 11, loser)
            else:
                scoring.record_score(m, director, loser, 11)

    def _create(self):
        rng = random.Random(2026)
        now = timezone.localdate()
        day = lambda n: now + timedelta(days=n)      # the demo is always current
        u = {key: self._user(key, name, organizer) for key, name, organizer in STAFF}
        self._user('admin', 'Site Admin', superuser=True)
        p = [self._user(f'p{i:02d}', name) for i, name in enumerate(PLAYER_NAMES, start=1)]
        director, pat = u['director'], u['player']

        # 1. Multiweek league: Week 1 played, Week 2 live, Week 3 draft --------------
        league = Event.objects.create(
            name='Riverside Tuesday League', kind=Event.KIND_LEAGUE, venue='Riverside Park Courts',
            address='400 Riverside Dr', start_date=day(-7), end_date=day(21),
            status=Event.STATUS_LIVE, registration_status=Event.REG_CLOSED, director=director,
            player_scoring=True, description='Six fixed teams, four courts, 6–8 PM. Targets change week to week.')
        EventRole.objects.create(event=league, user=u['coadmin'], role=EventRole.COADMIN)
        EventRole.objects.create(event=league, user=u['scorekeeper'], role=EventRole.SCOREKEEPER)
        mixed = Division.objects.create(event=league, level='intermediate', category='mixed',
                                        format=Division.FIXED, capacity=6)
        pairs = [(pat, p[0])] + [(p[i], p[i + 1]) for i in range(2, 12, 2)]
        for a, b in pairs:
            registration.register(a, mixed, partner=b.email, by_staff=True)
        w1 = Meeting.objects.create(event=league, number=1, date=day(-7), start_time=time(18),
                                    end_time=time(20), courts=4, slot_minutes=20)
        scheduling.ensure_plans(w1)
        MeetingPlan.objects.filter(meeting=w1).update(rule='count', matches_per_entry=2, total_matches=None)
        scheduling.generate_meeting(w1)
        scheduling.publish_meeting(w1)
        self._score_all(w1.matches.all(), director, rng)
        w1.status = Meeting.COMPLETED
        w1.save()

        w2 = scheduling.copy_meeting(w1)
        w2.date = day(0)
        w2.save()
        MeetingPlan.objects.filter(meeting=w2).update(matches_per_entry=3, rematch_policy='avoid_league')
        scheduling.generate_meeting(w2)
        scheduling.publish_meeting(w2)
        first_slot = list(w2.matches.filter(slot_index=0))
        self._score_all(first_slot, director, rng)
        w3 = scheduling.copy_meeting(w2)
        MeetingPlan.objects.filter(meeting=w3).update(matches_per_entry=2)

        # 2. Scramble with one spot left (Pat can join → 8 players → full rotation) ----
        scramble = Event.objects.create(
            name='Saturday Scramble Social', kind=Event.KIND_TOURNAMENT, venue='McLane Student Life Center',
            address='209 Speight Ave, Waco, TX 76706', start_date=day(4), status=Event.STATUS_UPCOMING,
            registration_status=Event.REG_OPEN, director=director,
            description='Rotate partners every round: with 8 players everyone partners everyone exactly once. '
                        'Fictional demo event, not run by the venue.')
        sdiv = Division.objects.create(event=scramble, level='beginner', category='mixed',
                                       format=Division.SCRAMBLE, capacity=8)
        for player in p[12:19]:
            registration.register(player, sdiv, by_staff=True)
        sm = Meeting.objects.create(event=scramble, number=1, date=day(4), start_time=time(9),
                                    end_time=time(11, 20), courts=2, slot_minutes=20)
        scheduling.ensure_plans(sm)

        # 3. Tournament open for registration, two divisions, shared players ------------
        classic = Event.objects.create(
            name='Fall Classic Doubles', kind=Event.KIND_TOURNAMENT, venue='Lakeview Athletic Club',
            address='88 Shore Rd', start_date=day(11), status=Event.STATUS_UPCOMING,
            registration_status=Event.REG_OPEN, director=director, ranking_basis='wins',
            description='Round robin, then a top-4 bracket in Advanced Men’s.')
        adv = Division.objects.create(event=classic, level='advanced', category='mens',
                                      format=Division.FIXED, capacity=6, playoff_size=4)
        women = Division.objects.create(event=classic, level='beginner', category='womens',
                                        format=Division.FIXED, capacity=8)
        for i in range(12, 20, 2):
            registration.register(p[i], adv, partner=p[i + 1].email, by_staff=True)
        registration.register(p[19], women, partner=p[20].email, by_staff=True)  # p20 also in Advanced Men's
        registration.register(p[21], women, partner=p[22].email, by_staff=True)
        cm = Meeting.objects.create(event=classic, number=1, date=day(11), start_time=time(8),
                                    end_time=time(12), courts=4, slot_minutes=25, rest_minutes=0)
        scheduling.ensure_plans(cm)
        MeetingPlan.objects.filter(meeting=cm).update(rule='rr1')

        # 4. Completed tournament: round robin → reviewed seeds → final → champion -------
        harvest = Event.objects.create(
            name='Harvest Cup', kind=Event.KIND_TOURNAMENT, venue='Riverside Park Courts',
            start_date=day(-17), status=Event.STATUS_LIVE, registration_status=Event.REG_CLOSED,
            director=director)
        hdiv = Division.objects.create(event=harvest, level='intermediate', category='mens',
                                       format=Division.FIXED, capacity=4, playoff_size=2)
        for i in range(4, 12, 2):
            registration.register(p[i], hdiv, partner=p[i + 1].email, by_staff=True)
        hm = Meeting.objects.create(event=harvest, number=1, date=day(-17), start_time=time(9),
                                    end_time=time(11), courts=2, slot_minutes=20)
        scheduling.ensure_plans(hm)
        MeetingPlan.objects.filter(meeting=hm).update(rule='rr1')
        scheduling.generate_meeting(hm)
        scheduling.publish_meeting(hm)
        self._score_all(hm.matches.all(), director, rng)
        state = playoffs.seeding_state(hdiv)
        if state['qualification_tie_ids']:
            playoffs.resolve_tie(hdiv, state['qualification_tie_ids'])
            state = playoffs.seeding_state(hdiv)
        playoffs.publish_seeds(hdiv, [e.pk for e in state['proposed']])
        final = hdiv.matches.get(stage=Match.PLAYOFF)
        scoring.record_score(final, director, 11, 8)
        harvest.status = Event.STATUS_COMPLETED
        harvest.save()

        # 5. Private event reachable only by invitation ---------------------------------
        private = Event.objects.create(
            name='Members Night Scramble', kind=Event.KIND_TOURNAMENT, venue='Oak Hollow Club (members)',
            start_date=day(8), status=Event.STATUS_UPCOMING, registration_status=Event.REG_OPEN,
            visibility=Event.VIS_PRIVATE, director=director, join_code=PRIVATE_CODE)
        pdiv = Division.objects.create(event=private, level='advanced', category='mixed',
                                       format=Division.SCRAMBLE, capacity=12)
        for player in p[:4]:
            registration.register(player, pdiv, by_staff=True)
