"""Configurable ranking rules: calculation, setup, locking, display and playoffs."""
import importlib
import random
from fractions import Fraction

from django.apps import apps
from django.contrib.admin.sites import site
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from competition.standings import (CRITERIA, DEFAULT_TIEBREAKERS, MatchResult, compute_standings, ranking_rules,
                                   ranking_sentence, tiebreak_order)
from events.models import Division, Event, Match, Sport
from events.services import match_changes, playoffs, roster, scoring
from events.services.standings import division_standings, rules_for
from .factories import PASSWORD, add_players, add_role, add_teams, make_division, make_event, make_meeting, make_user
from .test_reliability import add_match, day


def games(*rows):
    return [MatchResult(i, (a,), (b,), x, y) for i, (a, b, x, y) in enumerate(rows)]


def order(names, results, **kw):
    return [r.participant for r in compute_standings(names, results, **kw)]


class CalculationTests(SimpleTestCase):
    def row(self, rows, name):
        return next(r for r in rows if r.participant == name)

    def test_the_example_plus_sixteen_beats_plus_nine(self):
        # A and B: 3 wins, 1 loss each. A has +16, B has +9.
        res = games(('A', 'W', 11, 5), ('A', 'X', 11, 5), ('A', 'Y', 11, 5), ('Z', 'A', 11, 9),
                    ('B', 'W', 11, 7), ('B', 'X', 11, 7), ('B', 'Y', 11, 8), ('Z', 'B', 11, 9))
        rows = compute_standings('ABWXYZ', res)
        a, b = self.row(rows, 'A'), self.row(rows, 'B')
        self.assertEqual([(r.wins, r.losses, r.diff) for r in (a, b)], [(3, 1, 16), (3, 1, 9)])
        self.assertLess(a.rank, b.rank)
        self.assertEqual(a.tiebreak_note, 'point differential')

    def test_differential_never_beats_a_better_record(self):
        res = games(('A', 'B', 11, 9), ('A', 'C', 11, 9), ('B', 'C', 11, 0))
        rows = compute_standings('ABC', res)
        self.assertLess(self.row(rows, 'A').diff, self.row(rows, 'B').diff)
        self.assertEqual([r.participant for r in rows], ['A', 'B', 'C'])

    def test_negative_differentials_sort_correctly(self):
        res = games(('A', 'P', 5, 11), ('B', 'P', 2, 11), ('C', 'P', 9, 11))
        rows = compute_standings('ABCP', res)
        self.assertEqual([r.participant for r in rows], ['P', 'C', 'A', 'B'])
        self.assertEqual(self.row(rows, 'B').diff, -9)

    def test_uneven_matches_use_win_percentage(self):
        res = games(('A', 'W', 11, 9), ('A', 'X', 11, 9),                                           # 2-0, 100%
                    ('B', 'W', 11, 0), ('B', 'X', 11, 0), ('B', 'Y', 11, 0), ('Z', 'B', 11, 9))      # 3-1, 75%
        names = order('ABWXYZ', res)
        self.assertLess(names.index('A'), names.index('B'))
        most = order('ABWXYZ', res, basis='wins')
        self.assertLess(most.index('B'), most.index('A'))

    def test_equal_percentages_are_a_tie_for_the_tiebreakers(self):
        res = games(('A', 'W', 11, 10), ('X', 'A', 11, 10), ('B', 'W', 11, 0), ('B', 'X', 11, 0), ('Y', 'B', 11, 10), ('Z', 'B', 11, 10))
        rows = compute_standings('ABWXYZ', res)
        a, b = self.row(rows, 'A'), self.row(rows, 'B')
        self.assertEqual((a.win_pct, b.win_pct), (Fraction(1, 2), Fraction(1, 2)))
        self.assertLess(b.rank, a.rank)

    def test_percentages_are_exact(self):
        row = compute_standings('AB', games(('A', 'B', 11, 1), ('B', 'A', 11, 1), ('B', 'A', 11, 1)))
        self.assertEqual(self.row(row, 'A').win_pct, Fraction(1, 3))

    def test_nobody_played_yet_is_all_tied(self):
        rows = compute_standings('ABC', [])
        self.assertEqual([(r.rank, r.unresolved, r.diff) for r in rows], [(1, True, 0)] * 3)

    def test_each_criterion_can_decide(self):
        # All 1-0 and never met. A 20-15, B 11-5, C 15-9.
        res = games(('A', 'X', 20, 15), ('B', 'Y', 11, 5), ('C', 'Z', 15, 9))
        top = lambda key: [n for n in order('ABCXYZ', res, tiebreakers=[key]) if n in 'ABC'][0]
        self.assertEqual((top('scored'), top('conceded')), ('A', 'B'))
        self.assertIn(top('diff'), 'BC')
        self.assertEqual([n for n in order('ABCXYZ', res, tiebreakers=['diff', 'scored']) if n in 'ABC'], ['C', 'B', 'A'])

    def two(self, **kw):
        # Both 1-1 and never met. A: 30-25 (+5). B: 20-17 (+3).
        res = games(('A', 'X', 20, 10), ('Y', 'A', 15, 10), ('B', 'X', 11, 6), ('Y', 'B', 11, 9))
        return [n for n in order('ABXY', res, **kw) if n in 'AB']

    def test_order_of_tiebreakers_changes_the_result(self):
        self.assertEqual(self.two(tiebreakers=['diff', 'conceded']), ['A', 'B'])
        self.assertEqual(self.two(tiebreakers=['conceded', 'diff']), ['B', 'A'])
        self.assertEqual(self.two(tiebreakers=['scored']), ['A', 'B'])

    def test_head_to_head_before_or_after_differential(self):
        # A beat B, but B has the better differential; both 1-1.
        res = games(('A', 'B', 11, 10), ('X', 'A', 11, 0), ('B', 'X', 11, 0), ('X', 'Y', 11, 0))
        self.assertEqual([n for n in order('ABXY', res, tiebreakers=['h2h', 'diff']) if n in 'AB'], ['A', 'B'])
        self.assertEqual([n for n in order('ABXY', res, tiebreakers=['diff', 'h2h']) if n in 'AB'], ['B', 'A'])

    def test_head_to_head_is_ignored_unless_all_tied_teams_met(self):
        # A, B, C all 1-1. A beat C; B met neither. Without the check B would be pushed around unfairly.
        res = games(('A', 'C', 11, 9), ('X', 'A', 11, 9), ('B', 'Y', 11, 9), ('X', 'B', 11, 9), ('C', 'Y', 11, 9))
        rows = compute_standings('ABCXY', res, tiebreakers=['h2h'])
        tied = [r for r in rows if r.participant in 'ABC']
        self.assertTrue(all(r.unresolved and set(r.tied_with) == set('ABC') for r in tied))

    def test_circle_of_three_goes_to_the_next_tiebreaker(self):
        res = games(('A', 'B', 11, 5), ('B', 'C', 11, 5), ('C', 'A', 11, 9))
        rows = compute_standings('ABC', res, tiebreakers=['h2h', 'diff'])
        self.assertEqual([(r.participant, r.diff) for r in rows], [('A', 4), ('B', 0), ('C', -4)])
        self.assertFalse(any(r.unresolved for r in rows))

    def test_three_way_tie_restarts_for_the_two_left(self):
        # A circle of three, so head-to-head settles nothing at first. C falls behind on
        # differential; A and B are level on it, and then head-to-head decides: A beat B.
        res = games(('A', 'B', 11, 9), ('B', 'C', 11, 9), ('C', 'A', 11, 9), ('A', 'X', 11, 5), ('B', 'X', 11, 5), ('C', 'X', 11, 9))
        for ties in (['h2h', 'diff'], ['diff', 'h2h']):
            rows = {r.participant: r for r in compute_standings('ABCX', res, tiebreakers=ties)}
            self.assertEqual({rows[p].wins for p in 'ABC'}, {2})
            self.assertEqual(sorted('ABC', key=lambda p: rows[p].rank), ['A', 'B', 'C'])
            self.assertEqual(rows['A'].tiebreak_note, 'point differential, then head-to-head')
            self.assertEqual(rows['C'].tiebreak_note, 'point differential')

    def test_head_to_head_is_used_again_inside_each_smaller_group(self):
        # Among A-D: A and B 2-1, C and D 1-2. Outside games make all four 2-2. A beat B, C beat D.
        res = games(('A', 'B', 11, 9), ('A', 'C', 11, 9), ('B', 'C', 11, 9), ('B', 'D', 11, 9), ('D', 'A', 11, 9), ('C', 'D', 11, 9),
                    ('C', 'X', 11, 9), ('D', 'X', 11, 9), ('Y', 'A', 11, 9), ('Y', 'B', 11, 9))
        rows = compute_standings('ABCDXY', res, tiebreakers=['h2h'])
        self.assertEqual([r.participant for r in rows if r.participant in 'ABCD'], ['A', 'B', 'C', 'D'])
        self.assertFalse(any(r.unresolved for r in rows if r.participant in 'ABCD'))

    def test_head_to_head_is_fair_when_some_met_more_often(self):
        # A and B met three times, the others once: every team won half, so nobody is ahead.
        res = games(('A', 'B', 11, 9), ('A', 'B', 11, 9), ('B', 'A', 11, 9), ('C', 'A', 11, 9), ('B', 'C', 11, 9))
        rows = compute_standings('ABC', res, tiebreakers=['h2h'])
        self.assertTrue(all(r.unresolved and len(r.tied_with) == 3 for r in rows))

    def test_points_scored_is_not_points_conceded(self):
        res = games(('A', 'X', 20, 10), ('B', 'Y', 15, 14))
        self.assertEqual([n for n in order('ABXY', res, tiebreakers=['scored']) if n in 'AB'], ['A', 'B'])
        res = games(('A', 'X', 20, 18), ('B', 'Y', 15, 4))
        self.assertEqual([n for n in order('ABXY', res, tiebreakers=['conceded']) if n in 'AB'], ['B', 'A'])

    def test_four_teams_completely_level_are_flagged(self):
        res = games(('A', 'B', 11, 9), ('C', 'D', 11, 9), ('B', 'C', 11, 9), ('D', 'A', 11, 9))
        rows = compute_standings('ABCD', res)
        self.assertEqual([(r.rank, r.unresolved, len(r.tied_with)) for r in rows], [(1, True, 4)] * 4)

    def test_no_tiebreakers_at_all_flags_every_tie(self):
        res = games(('A', 'X', 11, 0), ('B', 'Y', 11, 9))
        rows = compute_standings('ABXY', res, tiebreakers=[])
        self.assertTrue(all(r.unresolved for r in rows))

    def test_only_finished_results_count(self):
        res = games(('A', 'B', 11, 3)) + [MatchResult(9, ('A',), ('B',), None, None), MatchResult(10, ('A',), ('B',), 7, 7)]
        self.assertEqual([r.played for r in compute_standings('AB', res)], [1, 1])

    def test_forfeits_use_the_events_points(self):
        res = [MatchResult(1, ('A',), ('B',), forfeit_winner='A', forfeit_points=15)]
        rows = compute_standings('AB', res)
        self.assertEqual([(r.participant, r.diff) for r in rows], [('A', 15), ('B', -15)])

    def test_individual_formats_never_use_head_to_head(self):
        self.assertEqual(tiebreak_order('record', ['h2h', 'diff'], team_format=False), ['diff'])
        self.assertNotIn('head-to-head', ranking_sentence('record', ['h2h', 'diff'], False))

    def test_repeats_unknown_and_duplicate_rules_are_dropped(self):
        self.assertEqual(tiebreak_order('record', ['record', 'diff', 'diff', 'bogus', 'h2h']), ['diff', 'h2h'])
        self.assertEqual(tiebreak_order('points', ['scored', 'record']), ['record'])

    def test_defaults(self):
        self.assertEqual(DEFAULT_TIEBREAKERS['record'], ['diff', 'h2h', 'scored'])
        self.assertEqual(ranking_rules('record')[0].split(' (')[0], 'Win-loss record')
        self.assertEqual(ranking_rules('record')[-1], 'Director decision')

    def test_random_tables_are_always_consistent(self):
        """Rank respects the primary method, every criterion order works, and input order never matters."""
        rng = random.Random(7)
        for _ in range(150):
            names = 'ABCDEF'[:rng.randint(3, 6)]
            res = []
            for i in range(rng.randint(0, 14)):
                a, b = rng.sample(names, 2)
                w = rng.randint(0, 9)
                res.append(MatchResult(i, (a,), (b,), *((11, w) if rng.random() < .5 else (w, 11))))
            ties = rng.sample(list(CRITERIA), rng.randint(0, 4))
            rows = compute_standings(names, res, tiebreakers=ties)
            self.assertEqual(sorted(r.participant for r in rows), sorted(names))
            for x, y in zip(rows, rows[1:]):
                self.assertGreaterEqual(x.win_pct, y.win_pct)
                self.assertLessEqual(x.rank, y.rank)
            again = compute_standings(list(reversed(names)), list(reversed(res)), tiebreakers=ties)
            self.assertEqual({r.participant: r.rank for r in rows}, {r.participant: r.rank for r in again})
            for r in rows:
                self.assertEqual(r.unresolved, sum(x.rank == r.rank for x in rows) > 1)


class Base(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, kind='tournament', name='Cup', start_date=day(3))
        self.div = make_division(self.event, capacity=8, playoff_size=2)
        self.teams = add_teams(self.div, 4)
        self.client.login(username=self.director.username, password=PASSWORD)
        self.edit = reverse('events:org_event_edit', args=[self.event.slug])
        self.slot = 0

    def week(self):
        if not hasattr(self, '_week'):
            self._week = make_meeting(self.event, 1, day=day(3))
            type(self._week).objects.filter(pk=self._week.pk).update(status='published')
            self._week.refresh_from_db()
        return self._week

    def play(self, a, b, x, y):
        m = add_match(self.week(), self.div, self.teams[a], self.teams[b], self.slot, 1)
        self.slot += 1
        return scoring.record_score(m, self.director, x, y)

    def data(self, **over):
        e = Event.objects.get(pk=self.event.pk)
        return {'name': e.name, 'kind': e.kind, 'host_club': e.host_club_id, 'venue': e.venue, 'address': '', 'city': e.city_id,
                'description': '', 'start_date': e.start_date,
                'visibility': e.visibility, 'status': e.status, 'registration_status': e.registration_status, 'forfeit_points': 11,
                'ranking_basis': 'record', 'tiebreak_1': 'diff', 'tiebreak_2': 'h2h', 'tiebreak_3': 'scored', 'tiebreak_4': ''} | over

    def rules(self):
        return Event.objects.values_list('ranking_basis', 'tiebreakers').get(pk=self.event.pk)

    def table(self):
        return [r.entry for r in division_standings(Division.objects.get(pk=self.div.pk))]


class SetupTests(Base):
    def test_new_events_get_the_default_order(self):
        self.assertEqual(self.rules(), ('record', ['diff', 'h2h', 'scored']))

    def test_create_page_offers_the_section_and_stores_the_choice(self):
        url = reverse('events:org_event_new')
        page = self.client.get(url)
        for text in ('Standings &amp; Tiebreaker Rules', 'Win-loss record', 'Point differential', 'Head-to-head record', 'Total points scored',
                     'Fewest points conceded'):
            self.assertContains(page, text)
        self.client.post(url, self.data(name='Fresh Cup', tiebreak_1='conceded', tiebreak_2='diff', tiebreak_3='', tiebreak_4='h2h'))
        e = Event.objects.get(name='Fresh Cup')
        self.assertEqual((e.ranking_basis, e.tiebreakers), ('record', ['conceded', 'diff', 'h2h']))

    def test_section_comes_after_format_and_scoring(self):
        html = self.client.get(reverse('events:org_event_new')).content.decode()
        self.assertLess(max(html.index(f'name="{n}"') for n in ('kind', 'forfeit_points', 'player_scoring')), html.index('Tiebreaker Rules'))
        self.assertLess(html.index('Tiebreaker Rules'), html.index('name="ranking_basis"'))

    def test_reordering_is_saved_and_shown_again(self):
        self.client.post(self.edit, self.data(tiebreak_1='h2h', tiebreak_2='scored', tiebreak_3='diff', tiebreak_4='conceded'))
        self.assertEqual(self.rules()[1], ['h2h', 'scored', 'diff', 'conceded'])
        form = self.client.get(self.edit).context['form']
        self.assertEqual([f.value() for f in form.tiebreak_fields], ['h2h', 'scored', 'diff', 'conceded'])

    def test_duplicates_are_refused(self):
        r = self.client.post(self.edit, self.data(tiebreak_1='diff', tiebreak_2='diff'))
        self.assertContains(r, 'Choose each tiebreaker once')
        self.assertEqual(self.rules()[1], ['diff', 'h2h', 'scored'])

    def test_repeating_the_primary_method_or_inventing_a_rule_is_refused(self):
        self.assertContains(self.client.post(self.edit, self.data(tiebreak_1='record')), 'already the primary')
        self.assertContains(self.client.post(self.edit, self.data(ranking_basis='points')), 'already the primary')
        for bad in ('h2h_wins', 'coin', '<script>'):
            self.assertEqual(self.client.post(self.edit, self.data(tiebreak_1=bad)).status_code, 200)
        self.assertEqual(self.rules(), ('record', ['diff', 'h2h', 'scored']))

    def test_points_as_primary(self):
        self.client.post(self.edit, self.data(ranking_basis='points', tiebreak_1='record', tiebreak_2='diff', tiebreak_3='h2h'))
        self.assertEqual(self.rules(), ('points', ['record', 'diff', 'h2h']))

    def test_rules_change_the_live_table_before_any_result_only(self):
        self.client.post(self.edit, self.data(tiebreak_1='conceded', tiebreak_2='', tiebreak_3=''))
        self.play(0, 2, 20, 10)
        self.play(1, 3, 11, 5)
        self.assertEqual(self.table()[:2], [self.teams[1], self.teams[0]])

    def test_every_sport_and_format_uses_the_same_rules(self):
        tennis = make_event(self.director, name='Serve', sport=Sport.objects.create(name='Tennis', slug='tennis'))
        solo = make_division(tennis, fmt=Division.SCRAMBLE, capacity=8)
        add_players(solo, 4, prefix='s')
        self.assertEqual(tennis.tiebreakers, ['diff', 'h2h', 'scored'])
        self.assertNotIn('head-to-head', rules_for(tennis, solo)['sentence'])
        self.assertEqual(len(division_standings(solo)), 4)

    def test_only_managers_can_change_them(self):
        co, scorer = make_user('co'), make_user('scorer')
        add_role(self.event, co, 'coadmin')
        add_role(self.event, scorer)
        for u, code in ((scorer, 404), (self.teams[0].player1, 404), (make_user('other', organizer=True), 404), (co, 302)):
            self.client.login(username=u.username, password=PASSWORD)
            self.assertEqual(self.client.post(self.edit, self.data(tiebreak_1='scored', tiebreak_3='diff')).status_code, code)
            self.assertEqual(self.rules()[1][0] == 'scored', code == 302)


class LockTests(Base):
    def test_first_result_locks_the_form(self):
        m = self.play(0, 1, 11, 4)
        page = self.client.get(self.edit)
        self.assertContains(page, 'Locked because play has started')
        self.client.post(self.edit, self.data(name='Renamed', ranking_basis='points', tiebreak_1='conceded', tiebreak_2='', tiebreak_3=''))
        self.assertEqual(self.rules(), ('record', ['diff', 'h2h', 'scored']))
        self.assertEqual(Event.objects.get(pk=self.event.pk).name, 'Renamed')          # other settings still save
        scoring.clear_result(m, self.director)
        self.assertFalse(Event.objects.get(pk=self.event.pk).ranking_locked)

    def test_forfeit_locks_too(self):
        m = add_match(self.week(), self.div, self.teams[0], self.teams[1])
        scoring.record_forfeit(m, self.director, 'A')
        self.assertTrue(Event.objects.get(pk=self.event.pk).ranking_locked)

    def test_scheduled_or_cancelled_matches_do_not_lock(self):
        m = add_match(self.week(), self.div, self.teams[0], self.teams[1])
        self.assertFalse(self.event.ranking_locked)
        match_changes.cancel(m, self.director)
        self.assertFalse(self.event.ranking_locked)

    def test_saving_directly_is_refused(self):
        self.play(0, 1, 11, 4)
        e = Event.objects.get(pk=self.event.pk)
        e.tiebreakers = ['scored']
        for kw in ({}, {'update_fields': ['tiebreakers']}):
            with self.assertRaises(ValidationError):
                e.save(**kw)
        e = Event.objects.get(pk=self.event.pk)
        e.ranking_basis = 'points'
        with self.assertRaises(ValidationError):
            e.save()
        e = Event.objects.get(pk=self.event.pk)
        e.venue = 'Elsewhere'
        e.save()

    def test_result_that_arrives_while_the_form_is_open(self):
        """The form was checked just before the result: the save itself still refuses."""
        from unittest import mock
        self.play(0, 1, 11, 4)
        with mock.patch('events.forms.Event.ranking_locked', new_callable=mock.PropertyMock, side_effect=[False, True, True, True, True, True, True]):
            r = self.client.post(self.edit, self.data(tiebreak_1='scored', tiebreak_3='diff'))
        self.assertContains(r, 'locked because play has started')
        self.assertEqual(self.rules()[1], ['diff', 'h2h', 'scored'])

    def test_django_admin_is_locked_too(self):
        admin = site._registry[Event]
        self.assertEqual(admin.get_readonly_fields(None, self.event), ())
        self.play(0, 1, 11, 4)
        self.assertEqual(admin.get_readonly_fields(None, Event.objects.get(pk=self.event.pk)), ('ranking_basis', 'tiebreakers', 'forfeit_points'))


class UpdateTests(Base):
    def places(self):
        """The same order everywhere it is shown."""
        div = Division.objects.get(pk=self.div.pk)
        want = [r.participant for r in division_standings(div)]
        public = self.client.get(reverse('events:standings', args=[self.event.slug]))
        organizer = self.client.get(reverse('events:org_playoffs', args=[self.event.slug, self.div.pk]))
        self.assertEqual([r.participant for r in public.context['rows']], want)
        self.assertEqual([r.participant for r in organizer.context['state']['rows']], want)
        self.assertEqual([e.pk for e in playoffs.seeding_state(div)['proposed']], want[:2])
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_LIVE)
        home = self.client.get(reverse('events:sport_home', args=['pickleball']))
        leaders = next(x for x in home.context['live'] if x['event'] == self.event)['leaders']
        if leaders:
            self.assertEqual([r.participant for r in leaders[0][1]], want[:3])
        return want

    def test_submit_correct_clear_cancel_and_withdraw_all_update(self):
        ids = [t.pk for t in self.teams]
        m = self.play(0, 1, 11, 4)
        self.assertEqual(self.places()[0], ids[0])
        scoring.record_score(m, self.director, 4, 11)                # corrected
        self.assertEqual(self.places()[0], ids[1])
        scoring.clear_result(m, self.director)                       # deleted
        self.assertTrue(all(r.played == 0 for r in division_standings(self.div)))
        match_changes.cancel(m, self.director)                       # invalidated
        self.assertTrue(all(r.played == 0 for r in division_standings(self.div)))
        self.play(2, 3, 11, 0)
        self.assertEqual(self.places()[0], ids[2])
        add_match(self.week(), self.div, self.teams[2], self.teams[0], 9, 1)
        roster.withdraw(self.teams[2], self.director)                # forfeits what is left
        self.assertEqual(next(r for r in division_standings(self.div) if r.entry == self.teams[0]).wins, 1)

    def test_forfeit_score_is_used_and_then_locks(self):
        self.client.post(self.edit, self.data(forfeit_points=15))
        m = add_match(self.week(), self.div, self.teams[0], self.teams[1])
        scoring.record_forfeit(m, self.director, 'A')
        self.assertEqual(division_standings(Division.objects.get(pk=self.div.pk))[0].diff, 15)
        page = self.client.post(self.edit, self.data(forfeit_points=21))
        self.assertEqual(Event.objects.get(pk=self.event.pk).forfeit_points, 15)
        self.assertContains(self.client.get(self.edit), 'what a forfeit is worth')
        e = Event.objects.get(pk=self.event.pk)
        e.forfeit_points = 21
        with self.assertRaises(ValidationError):
            e.save()

    def test_weekly_table_uses_the_same_rules(self):
        self.play(0, 2, 20, 10)
        self.play(1, 3, 11, 5)
        self.assertEqual([r.entry for r in division_standings(self.div, self.week())][:2], [self.teams[0], self.teams[1]])


class DisplayTests(Base):
    def test_columns_signs_and_explanation(self):
        self.play(0, 1, 11, 4)
        for url in (reverse('events:standings', args=[self.event.slug]), reverse('events:org_playoffs', args=[self.event.slug, self.div.pk])):
            page = self.client.get(url)
            for text in ('>PD<', '+7', '-7', 'Ranked by win-loss record', 'Ties are broken by point differential, then head-to-head, then total points scored'):
                self.assertContains(page, text)
        html = self.client.get(reverse('events:standings', args=[self.event.slug])).content.decode()
        for title in ('Rank', 'Matches played', 'Points for', 'Points against', 'Point differential'):
            self.assertIn(f'title="{title}"', html)
        self.assertLess(html.index('</table>'), html.index('Ranked by win-loss record'))

    def test_participants_see_the_rules_before_registering(self):
        self.client.logout()
        self.assertContains(self.client.get(self.event.get_absolute_url()), 'Ranked by win-loss record')
        self.client.login(username=make_user('pat').username, password=PASSWORD)
        page = self.client.get(reverse('events:join', args=[self.event.slug]))
        self.assertContains(page, 'Ranked by win-loss record')
        self.assertLess(page.content.decode().index('Ranked by'), page.content.decode().index('>Confirm<'))

    def test_organizer_reviews_them_before_announcing(self):
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_DRAFT)
        page = self.client.get(reverse('events:org_event', args=[self.event.slug]))
        for text in ('Review these before you announce', 'Ranked by win-loss record', 'Announce', '#ranking'):
            self.assertContains(page, text)
        self.play(0, 1, 11, 4)
        self.assertContains(self.client.get(reverse('events:org_event', args=[self.event.slug])), 'Locked: play has started')

    def test_mixed_event_explains_scrambles(self):
        make_division(self.event, fmt=Division.SCRAMBLE, capacity=8, level='advanced')
        self.assertContains(self.client.get(self.event.get_absolute_url()), 'not used in scrambles')

    def test_formats_without_standings_show_no_rules(self):
        from unittest import mock
        with mock.patch.object(Event, 'STANDINGS_KINDS', ()):
            for url in (self.event.get_absolute_url(), reverse('events:org_event', args=[self.event.slug]),
                        reverse('events:join', args=[self.event.slug]), reverse('events:standings', args=[self.event.slug])):
                self.assertNotContains(self.client.get(url), 'Ranked by')


class PlayoffTests(Base):
    def test_qualification_and_seeding_follow_the_configured_order(self):
        self.client.post(self.edit, self.data(tiebreak_1='conceded', tiebreak_2='diff', tiebreak_3=''))
        self.play(0, 3, 30, 12)      # +18, conceded 12
        self.play(1, 3, 11, 5)       # +6, conceded 5
        self.play(2, 3, 11, 8)       # +3, conceded 8
        self.assertEqual(playoffs.seeding_state(Division.objects.get(pk=self.div.pk))['proposed'], [self.teams[1], self.teams[2]])
        self.client.post(reverse('events:org_playoffs', args=[self.event.slug, self.div.pk]),
                         {'action': 'publish', 'seed': [self.teams[1].pk, self.teams[2].pk]})
        final = self.div.matches.get(stage=Match.PLAYOFF)
        self.assertEqual((final.a1, final.b1), (self.teams[1], self.teams[2]))

    def test_default_order_qualifies_by_differential(self):
        self.play(0, 3, 30, 12)
        self.play(1, 3, 11, 5)
        self.play(2, 3, 11, 8)
        self.assertEqual(playoffs.seeding_state(self.div)['proposed'], [self.teams[0], self.teams[1]])

    def test_tie_at_the_cut_is_flagged_not_decided(self):
        for i in range(3):
            self.play(i, 3, 11, 5)
        page = self.client.get(reverse('events:org_playoffs', args=[self.event.slug, self.div.pk]))
        self.assertContains(page, 'This tie decides who qualifies')
        self.client.post(reverse('events:org_playoffs', args=[self.event.slug, self.div.pk]),
                         {'action': 'publish', 'seed': [t.pk for t in self.teams[:2]]})
        self.assertFalse(Division.objects.get(pk=self.div.pk).seeds_published)
        playoffs.resolve_tie(self.div, [self.teams[2].pk, self.teams[0].pk, self.teams[1].pk])
        self.assertEqual(playoffs.seeding_state(self.div)['proposed'], [self.teams[2], self.teams[0]])

    def test_correction_can_change_who_qualifies(self):
        self.play(0, 3, 11, 5)
        self.play(1, 3, 11, 6)
        m = self.play(2, 3, 11, 7)
        self.assertEqual(playoffs.seeding_state(self.div)['proposed'], [self.teams[0], self.teams[1]])
        scoring.record_score(m, self.director, 11, 0)
        self.assertEqual(playoffs.seeding_state(self.div)['proposed'], [self.teams[2], self.teams[0]])


class MigrationTests(Base):
    """Events under way keep their exact rules; the others get the new defaults."""

    def migrate(self):
        importlib.import_module('events.migrations.0009_tiebreakers').keep_rules_of_events_under_way(apps, None)

    def test_started_event_keeps_the_old_order_and_table(self):
        Event.objects.filter(pk=self.event.pk).update(ranking_basis='wins', tiebreakers=[])
        # All 1-1: 0 beat 1; 0 has the worst differential. Old rules: head-to-head first.
        self.play(0, 1, 11, 10)
        self.play(2, 0, 11, 0)
        self.play(1, 3, 11, 0)
        Event.objects.filter(pk=self.event.pk).update(ranking_basis='wins')
        self.migrate()
        self.assertEqual(self.rules(), ('wins', ['h2h_wins', 'diff', 'scored']))
        table = self.table()
        self.assertLess(table.index(self.teams[0]), table.index(self.teams[1]))
        self.assertContains(self.client.get(reverse('events:standings', args=[self.event.slug])), 'Head-to-head wins among the tied teams')
        self.assertEqual(self.client.get(self.edit).status_code, 200)

    def test_event_without_results_gets_the_new_defaults(self):
        for old, new in (('wins', ('record', ['diff', 'h2h', 'scored'])), ('points', ('points', ['record', 'diff', 'h2h']))):
            Event.objects.filter(pk=self.event.pk).update(ranking_basis=old)
            self.migrate()
            self.assertEqual(self.rules(), new)

    def test_started_points_event_keeps_its_order(self):
        self.play(0, 1, 11, 4)
        Event.objects.filter(pk=self.event.pk).update(ranking_basis='points')
        self.migrate()
        self.assertEqual(self.rules(), ('points', ['wins', 'diff', 'h2h_wins']))

    def test_started_event_with_earlier_rules_can_still_change_other_settings(self):
        self.play(0, 1, 11, 4)
        Event.objects.filter(pk=self.event.pk).update(ranking_basis='wins', tiebreakers=['h2h_wins', 'diff', 'scored'])
        self.client.post(self.edit, self.data(name='Renamed'))
        self.assertEqual(Event.objects.get(pk=self.event.pk).name, 'Renamed')
        self.assertEqual(self.rules(), ('wins', ['h2h_wins', 'diff', 'scored']))

    def test_old_head_to_head_becomes_the_new_one_if_the_event_is_reopened(self):
        Event.objects.filter(pk=self.event.pk).update(ranking_basis='wins', tiebreakers=['h2h_wins', 'diff', 'scored'])
        form = self.client.get(self.edit).context['form']
        self.assertEqual([f.value() for f in form.tiebreak_fields], ['h2h', 'diff', 'scored', ''])

    def test_legacy_matches_the_earlier_calculation(self):
        """Every small results table ranks exactly as the previous code did."""
        def old(names, res):
            stats = {p: [0, 0, 0, 0] for p in names}
            for m in res:
                (a,), (b,) = m.side_a, m.side_b
                for p, x, y in ((a, m.score_a, m.score_b), (b, m.score_b, m.score_a)):
                    s = stats[p]
                    s[0 if x > y else 1] += 1
                    s[2] += x
                    s[3] += y

            def h2h(group):
                w = dict.fromkeys(group, 0)
                for m in res:
                    (a,), (b,) = m.side_a, m.side_b
                    if a in w and b in w:
                        w[a if m.score_a > m.score_b else b] += 1
                return w

            def split(group, key):
                return [[p for p in group if key(p) == k] for k in sorted({key(p) for p in group}, reverse=True)]

            def resolve(group, step=0):
                if len(group) == 1 or step == 3:
                    return [group]
                table = h2h(group)
                key = [lambda p: table[p], lambda p: stats[p][2] - stats[p][3], lambda p: stats[p][2]][step]
                return [g for part in split(group, key) for g in resolve(part, step + 1)]
            groups = [g for part in split(list(names), lambda p: (stats[p][0], -stats[p][1])) for g in resolve(part)]
            return [frozenset(g) for g in groups]
        rng = random.Random(11)
        for _ in range(300):
            names = 'ABCDEF'[:rng.randint(2, 6)]
            res = []
            for i in range(rng.randint(0, 12)):
                a, b = rng.sample(names, 2)
                w = rng.randint(6, 9)
                res.append(MatchResult(i, (a,), (b,), *((11, w) if rng.random() < .5 else (w, 11))))
            rows = compute_standings(names, res, basis='wins', tiebreakers=['h2h_wins', 'diff', 'scored'], team_format=True)
            now = [frozenset(r.participant for r in rows if r.rank == k) for k in sorted({r.rank for r in rows})]
            self.assertEqual(now, old(names, res), res)
