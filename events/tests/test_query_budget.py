"""Pages must not do more database work as an event grows."""
from datetime import time, timedelta

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from events.models import Division, Entry, Event, Match, Meeting
from events.permissions import can_submit_score, roles_for
from events.services import scheduling, scoring
from .factories import add_players, add_role, add_teams, make_division, make_event, make_meeting, make_user


class QueryBudgetTests(TestCase):
    def build(self, teams, key):
        director = make_user(f'dir{key}', organizer=True)
        event = make_event(director, name=f'Event {key}', status=Event.STATUS_LIVE, player_scoring=True)
        fixed = make_division(event, capacity=30)
        scramble = make_division(event, fmt=Division.SCRAMBLE, capacity=40, level='beginner')
        first = add_teams(fixed, teams, prefix=f'{key}t')[0]
        add_players(scramble, teams * 2, prefix=f'{key}s')
        today = timezone.localdate()
        for n, offset in ((1, -7), (2, 0), (3, 7)):
            m = make_meeting(event, n, day=today + timedelta(days=offset), courts=10, end=time(22),
                             rule='count', matches_per_entry=2, rematch_policy='allow')
            scheduling.generate_meeting(m)
            scheduling.publish_meeting(m)
        for m in event.matches.filter(meeting__number=1):
            scoring.record_score(m, director, 11, 4)
        match = first.division.matches.filter(meeting__number=2).first()
        return event, director, first.player1, fixed, match

    def counts(self, event, director, player, fixed, match):
        def u(name, *args):
            return reverse(f'events:{name}', args=args)
        pages = {
            'home': (None, u('sport_home', event.sport.slug)), 'events': (None, u('public_events')),
            'event': (None, u('detail', event.slug)), 'schedule': (player, u('schedule', event.slug)),
            'standings': (None, u('standings', event.slug)), 'me': (player, u('me', event.slug)),
            'event (player)': (player, u('detail', event.slug)), 'score': (player, u('match_score', match.pk)),
            'hub': (director, u('org_event', event.slug)), 'roster': (director, u('org_roster', event.slug)),
            'courts': (director, u('org_courts', event.slug)), 'planner': (director, u('org_meeting', event.slug, 2)),
            'playoffs': (director, u('org_playoffs', event.slug, fixed.pk)),
        }
        out = {}
        for name, (user, url) in pages.items():
            c = Client()
            if user:
                c.force_login(user)
            c.get(url)
            with CaptureQueriesContext(connection) as q:
                self.assertEqual(c.get(url).status_code, 200, name)
            out[name] = len(q)
        return out

    def test_a_bigger_event_needs_no_more_queries(self):
        small = self.counts(*self.build(4, 'a'))
        Event.objects.filter(name='Event a').update(status=Event.STATUS_DRAFT)      # keep it off the shared lists
        big = self.counts(*self.build(12, 'b'))
        for name in small:
            # A little room: a few lookups depend on what the page happens to show.
            self.assertLessEqual(big[name], small[name] + 4, f'{name}: {small[name]} -> {big[name]}')
            self.assertLess(big[name], 80, name)

    def test_more_events_add_little_to_the_lists(self):
        director = make_user('director', organizer=True)

        def add(n):
            e = make_event(director, name=f'E{n}')
            make_division(e)
            make_division(e, level='beginner')

        def count():
            with CaptureQueriesContext(connection) as q:
                self.client.get(reverse('events:public_events'), follow=True)
            return len(q)
        add(0)
        count()
        one = count()
        for n in range(1, 8):
            add(n)
        self.assertEqual(count(), one)


class SameAnswersTests(TestCase):
    """The faster lookups give the same answers as the plain ones."""

    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)

    def test_divisions_keep_their_order_and_counts(self):
        for level in ('intermediate', 'beginner', 'advanced'):
            d = make_division(self.event, level=level, category='womens')
            make_division(self.event, level=level, category='mens')
            add_teams(d, 2, prefix=level)
        entry = Entry.objects.filter(division__event=self.event).first()
        Entry.objects.filter(pk=entry.pk).update(status=Entry.WITHDRAWN)
        plain, fast = list(self.event.divisions.all()), list(self.event.divisions.with_spots())
        self.assertEqual([d.pk for d in plain], [d.pk for d in fast])
        self.assertEqual([d.spots_taken for d in plain], [d.spots_taken for d in fast])
        self.assertIn(1, [d.spots_taken for d in fast])

    def test_registering_always_counts_afresh(self):
        d = make_division(self.event, capacity=2)
        shown = self.event.divisions.with_spots().get(pk=d.pk)
        add_teams(Division.objects.get(pk=d.pk), 2)
        self.assertEqual((shown.spots_taken, Division.objects.get(pk=d.pk).spots_taken), (0, 2))
        from events.services.registration import DivisionFull, register
        with self.assertRaises(DivisionFull):
            register(make_user('late'), shown, partner='Guest', by_staff=True)

    def test_score_permission_is_the_same_with_shared_roles(self):
        d = make_division(self.event)
        team = add_teams(d, 4)[0]
        self.event.player_scoring = True
        self.event.save()
        week = make_meeting(self.event, 1, matches_per_entry=2)
        scheduling.generate_meeting(week)
        co, scorer = make_user('co'), make_user('scorer')
        add_role(self.event, co, 'coadmin')
        add_role(self.event, scorer)
        for status in (Meeting.DRAFT, Meeting.PUBLISHED):
            Meeting.objects.filter(pk=week.pk).update(status=status)
            for user in (self.director, co, scorer, team.player1, make_user(f'x{status}')):
                for m in Match.objects.filter(meeting=week):
                    self.assertEqual(can_submit_score(user, m), can_submit_score(user, m, roles_for(user, self.event)))
