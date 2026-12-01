"""Weekly league planner scenarios."""
from collections import Counter
from datetime import time
from itertools import combinations

from django.test import TestCase
from django.urls import reverse

from events.models import Division, Match, MeetingPlan
from events.services import scheduling, scoring
from events.services.standings import division_standings
from .factories import add_players, add_teams, make_division, make_event, make_meeting, make_user


def per_entry(meeting):
    c = Counter()
    for m in meeting.matches.exclude(status=Match.CANCELLED):
        for e in m.entry_ids():
            c[e] += 1
    return c


class LeagueWeeksTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, capacity=6)
        self.teams = add_teams(self.div, 6)

    def test_six_teams_two_then_three_and_week2_edit_keeps_week1(self):
        w1 = make_meeting(self.event, 1, courts=4, start=time(18), end=time(20), matches_per_entry=2)
        report = scheduling.generate_meeting(w1)
        self.assertEqual(w1.matches.count(), 6)
        self.assertEqual(report['problems'], [])
        self.assertEqual(set(per_entry(w1).values()), {2})
        self.assertEqual(scheduling.meeting_conflicts(w1), [])
        scheduling.publish_meeting(w1)
        for m in w1.matches.all():
            scoring.record_score(m, self.director, 11, 6)
        week1_snapshot = sorted(w1.matches.values_list('pk', 'score_a', 'score_b', 'slot_index', 'court'))
        week1_table = [(r.participant, r.wins, r.points_for) for r in division_standings(self.div, meeting=w1)]

        w2 = scheduling.copy_meeting(w1)
        self.assertEqual(w2.number, 2)
        plan = w2.plans.get()
        self.assertEqual(plan.matches_per_entry, 2)   # copied settings
        plan.matches_per_entry = 3
        plan.rematch_policy = 'avoid_league'
        plan.save()
        scheduling.generate_meeting(w2)
        self.assertEqual(w2.matches.count(), 9)
        self.assertEqual(set(per_entry(w2).values()), {3})
        # 2 + 3 = 5 = every other team once: no rematch across the league was needed.
        pairs = Counter(frozenset(m.entry_ids()) for m in Match.objects.filter(division=self.div))
        self.assertEqual(max(pairs.values()), 1)

        # Edit Week 2 again (change roster and targets) and regenerate: Week 1 untouched.
        plan.matches_per_entry = 2
        plan.save()
        plan.absent.add(self.teams[0])
        scheduling.generate_meeting(w2)
        self.assertEqual(w2.matches.count(), 5)  # 5 teams x 2 = 10 appearances / 2
        self.assertEqual(sorted(w1.matches.values_list('pk', 'score_a', 'score_b', 'slot_index', 'court')),
                         week1_snapshot)
        self.assertEqual([(r.participant, r.wins, r.points_for) for r in division_standings(self.div, meeting=w1)],
                         week1_table)

    def test_regenerating_keeps_completed_matches_in_same_week(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        first = w.matches.order_by('slot_index', 'court').first()
        scoring.record_score(first, self.director, 11, 3)
        scheduling.generate_meeting(w)
        first.refresh_from_db()
        self.assertEqual((first.score_a, first.score_b), (11, 3))
        self.assertEqual(w.matches.count(), 6)
        self.assertEqual(set(per_entry(w).values()), {2})
        self.assertEqual([c for c in scheduling.meeting_conflicts(w) if c['hard']], [])

    def test_unplaceable_matches_are_reported_not_dropped(self):
        w = make_meeting(self.event, 1, courts=1, start=time(18), end=time(19), matches_per_entry=3)
        report = scheduling.generate_meeting(w)
        self.assertEqual(w.matches.count(), 9)
        unplaced = w.matches.filter(slot_index__isnull=True).count()
        self.assertEqual(unplaced, 6)
        self.assertTrue(any('could not be placed' in p for p in report['problems']))
        self.assertTrue(any(s['kind'] == 'extend' and '9:00 PM' in s['text'] for s in report['suggestions']))
        with self.assertRaises(ValueError):
            scheduling.publish_meeting(w)

    def test_rest_period_respected(self):
        w = make_meeting(self.event, 1, courts=4, start=time(18), end=time(20), rest=20, matches_per_entry=3)
        scheduling.generate_meeting(w)
        self.assertEqual(w.matches.filter(slot_index__isnull=True).count(), 0)
        self.assertEqual(scheduling.meeting_conflicts(w), [])

    def test_requested_pairing_honoured(self):
        w = make_meeting(self.event, 1, matches_per_entry=1)
        plan = w.plans.get()
        a, b = self.teams[0], self.teams[5]
        plan.requested.create(entry_a=a, entry_b=b)
        scheduling.generate_meeting(w)
        self.assertTrue(any(set(m.entry_ids()) == {a.pk, b.pk} for m in w.matches.all()))


class TargetConflictTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event)
        add_teams(self.div, 5)

    def test_five_teams_two_each_four_total_is_clear_conflict(self):
        w = make_meeting(self.event, 1, matches_per_entry=2, total_matches=4)
        analysis = scheduling.analyze_meeting(w)
        t = analysis['divisions'][0]['target']
        self.assertEqual(t['status'], 'conflict')
        self.assertIn('needs 5 matches, not 4', t['summary'])
        report = scheduling.generate_meeting(w)
        self.assertEqual(w.matches.count(), 0)
        self.assertTrue(report['blocked'])
        # The director resolves it explicitly.
        MeetingPlan.objects.filter(meeting=w).update(target_choice='use_per')
        scheduling.generate_meeting(w)
        self.assertEqual(w.matches.count(), 5)

    def test_planner_page_and_live_analysis_explain_conflict(self):
        w = make_meeting(self.event, 1, matches_per_entry=2, total_matches=4)
        self.client.force_login(self.director)
        page = self.client.get(reverse('events:org_meeting', args=[self.event.slug, 1]))
        self.assertContains(page, 'Targets conflict')
        self.assertContains(page, 'Resolve the targets first')
        self.assertContains(page, 'needs 5 matches, not 4')
        plan = w.plans.get()
        resp = self.client.post(reverse('events:org_meeting_analyze', args=[self.event.slug, 1]), {
            f'p{plan.pk}-rule': 'count', f'p{plan.pk}-matches_per_entry': '2', f'p{plan.pk}-total_matches': '5',
            'm-courts': '2', 'm-slot_minutes': '20', 'm-start_time': '18:00', 'm-end_time': '19:00'})
        data = resp.json()
        self.assertEqual(data['divisions'][0]['target']['status'], 'ok')
        self.assertEqual(data['total'], 5)
        self.assertTrue(data['capacity']['fits'])

    def test_uneven_total_lets_director_decide(self):
        w = make_meeting(self.event, 1, matches_per_entry=3)
        t = scheduling.analyze_meeting(w)['divisions'][0]['target']
        self.assertEqual(t['status'], 'needs_choice')
        self.assertEqual([c['total'] for c in t['choices']], [7, 8])
        MeetingPlan.objects.filter(meeting=w).update(target_choice='up')
        scheduling.generate_meeting(w)
        self.assertEqual(w.matches.count(), 8)
        self.assertEqual(sorted(per_entry(w).values()), [3, 3, 3, 3, 4])

    def test_generate_via_planner_post(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        plan = w.plans.get()
        self.client.force_login(self.director)
        resp = self.client.post(reverse('events:org_meeting', args=[self.event.slug, 1]), {
            'm-date': '2026-12-01', 'm-start_time': '18:00', 'm-end_time': '20:00', 'm-courts': '4',
            'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '',
            f'p{plan.pk}-rule': 'count', f'p{plan.pk}-matches_per_entry': '2', f'p{plan.pk}-total_matches': '',
            f'p{plan.pk}-target_choice': '', f'p{plan.pk}-rematch_policy': 'avoid_meeting', 'then': 'generate'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(w.matches.count(), 5)


class RoundRobinCapacityTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, kind='tournament')
        self.div = make_division(self.event)
        add_teams(self.div, 4)

    def test_four_teams_one_court_one_hour_vs_two_hours(self):
        one = make_meeting(self.event, 1, courts=1, start=time(9), end=time(10), slot=20, rule='rr1')
        a = scheduling.analyze_meeting(one)
        self.assertEqual(a['total'], 6)
        self.assertEqual(a['capacity']['capacity'], 3)
        self.assertFalse(a['capacity']['fits'])
        scheduling.generate_meeting(one)
        self.assertEqual(one.matches.filter(slot_index__isnull=False).count(), 3)
        self.assertEqual(one.matches.filter(slot_index__isnull=True).count(), 3)

        two = make_meeting(self.event, 2, courts=1, start=time(9), end=time(11), slot=20, rule='rr1')
        a = scheduling.analyze_meeting(two)
        self.assertTrue(a['capacity']['fits'])
        scheduling.generate_meeting(two)
        self.assertEqual(two.matches.filter(slot_index__isnull=False).count(), 6)
        pairs = {frozenset(m.entry_ids()) for m in two.matches.all()}
        self.assertEqual(len(pairs), 6)


class ScrambleTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, kind='tournament')
        self.div = make_division(self.event, fmt=Division.SCRAMBLE, capacity=8)

    def test_eight_players_two_courts_seven_rounds_full_rotation(self):
        players = add_players(self.div, 8)
        w = make_meeting(self.event, 1, courts=2, start=time(9), end=time(11, 20), slot=20, rule='rotation')
        report = scheduling.generate_meeting(w)
        self.assertEqual(report['problems'], [])
        ms = list(w.matches.all())
        self.assertEqual(len(ms), 14)
        self.assertEqual(len({m.slot_index for m in ms}), 7)
        partners = Counter()
        for m in ms:
            partners[frozenset(m.side_entry_ids('A'))] += 1
            partners[frozenset(m.side_entry_ids('B'))] += 1
        for a, b in combinations([p.pk for p in players], 2):
            self.assertEqual(partners[frozenset((a, b))], 1)
        self.assertEqual(scheduling.meeting_conflicts(w), [])

    def test_impossible_rotation_and_short_window_are_explained(self):
        add_players(self.div, 6)
        w = make_meeting(self.event, 1, courts=2, rule='rotation')
        t = scheduling.analyze_meeting(w)['divisions'][0]
        self.assertFalse(t['target']['ready'])
        self.assertIn('impossible with 6 players', t['target']['summary'])
        self.assertEqual({s.get('players') for s in t['rotation']['suggestions'] if s['kind'] == 'roster'}, {5, 8})

    def test_rotation_window_too_short(self):
        add_players(self.div, 8)
        w = make_meeting(self.event, 1, courts=2, start=time(9), end=time(11), slot=20, rule='rotation')
        rot = scheduling.analyze_meeting(w)['divisions'][0]['rotation']
        self.assertFalse(rot['fits'])
        self.assertIn('needs 7 slots', ' '.join(rot['messages']))

    def test_player_in_two_divisions_never_double_booked(self):
        fixed = make_division(self.event, level='advanced', category='mens', capacity=4)
        players = add_players(self.div, 8)
        shared_user = players[0].player1
        from events.services import registration
        registration.register(shared_user, fixed, partner='Guest Partner', by_staff=True)
        add_teams(fixed, 3, prefix='f')
        w = make_meeting(self.event, 1, courts=4, start=time(9), end=time(13), slot=20)
        MeetingPlan.objects.filter(meeting=w, division=self.div).update(rule='rotation')
        MeetingPlan.objects.filter(meeting=w, division=fixed).update(rule='rr1')
        scheduling.generate_meeting(w)
        slots = [m.slot_index for m in Match.objects.filter(meeting=w, lineup__user=shared_user)]
        self.assertEqual(len(slots), len(set(slots)))
        self.assertEqual(len(slots), 7 + 3)
        self.assertEqual([c for c in scheduling.meeting_conflicts(w) if c['hard']], [])
