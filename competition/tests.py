"""Unit tests for the framework-independent competition logic."""
from collections import Counter
from itertools import combinations
from unittest import TestCase

from competition import pairing, playoffs, rotation, scheduler, standings, targets


class TargetTests(TestCase):
    def test_six_teams_two_each_is_six_matches(self):
        a = targets.analyze_targets(6, per_entry=2)
        self.assertTrue(a.ready)
        self.assertEqual(a.total, 6)

    def test_six_teams_three_each_is_nine_matches(self):
        a = targets.analyze_targets(6, per_entry=3)
        self.assertEqual(a.total, 9)
        self.assertEqual(a.distribution, {3: 6})

    def test_five_teams_two_each_and_four_total_conflicts(self):
        a = targets.analyze_targets(5, per_entry=2, total=4)
        self.assertEqual(a.status, 'conflict')
        self.assertFalse(a.ready)
        self.assertIn('needs 5 matches, not 4', a.summary)
        self.assertIn('3 teams play 2 matches, 2 teams play 1 match', ' '.join(a.messages))
        self.assertEqual({c['key'] for c in a.choices}, {'use_per', 'use_total'})

    def test_conflict_resolved_by_director_choice(self):
        a = targets.analyze_targets(5, per_entry=2, total=4, choice='use_total')
        self.assertTrue(a.ready)
        self.assertEqual(a.total, 4)
        self.assertEqual(a.distribution, {2: 3, 1: 2})

    def test_odd_appearances_need_a_choice(self):
        a = targets.analyze_targets(5, per_entry=3)
        self.assertEqual(a.status, 'needs_choice')
        self.assertEqual([c['total'] for c in a.choices], [7, 8])
        a = targets.analyze_targets(5, per_entry=3, choice='down')
        self.assertEqual(a.total, 7)
        self.assertEqual(a.distribution, {3: 4, 2: 1})

    def test_uneven_total_shows_distribution(self):
        a = targets.analyze_targets(6, total=7)
        self.assertEqual(a.status, 'needs_choice')
        self.assertEqual(a.distribution, {3: 2, 2: 4})

    def test_round_robin_four_teams_is_six(self):
        a = targets.analyze_targets(4, rule=targets.RULE_RR_ONCE)
        self.assertEqual(a.total, 6)
        a2 = targets.analyze_targets(4, rule=targets.RULE_RR_TWICE)
        self.assertEqual(a2.total, 12)

    def test_one_court_twenty_minute_slots(self):
        one_hour = targets.analyze_capacity(6, courts=1, window_minutes=60, slot_minutes=20)
        self.assertEqual(one_hour.capacity, 3)
        self.assertFalse(one_hour.fits)
        self.assertIn({'kind': 'extend', 'minutes': 60,
                       'text': 'Extend the time window by 60 minutes.'}, one_hour.suggestions)
        two_hours = targets.analyze_capacity(6, courts=1, window_minutes=120, slot_minutes=20)
        self.assertEqual(two_hours.capacity, 6)
        self.assertTrue(two_hours.fits)

    def test_rest_requirement_flagged(self):
        cap = targets.analyze_capacity(3, courts=4, window_minutes=80, slot_minutes=20,
                                       rest_minutes=20, max_per_participant=3)
        self.assertFalse(cap.fits)
        self.assertTrue(any(s['kind'] == 'rest' for s in cap.suggestions))

    def test_scramble_units(self):
        a = targets.analyze_targets(8, per_entry=2, per_match=4, noun='player')
        self.assertEqual(a.total, 4)


class PairingTests(TestCase):
    def test_targets_met_without_rematches(self):
        teams = list('ABCDEF')
        res = pairing.choose_matchups(teams, {t: 2 for t in teams})
        self.assertEqual(len(res.matchups), 6)
        self.assertEqual(set(res.assigned.values()), {2})
        self.assertEqual(res.repeats_in_meeting, 0)

    def test_required_pairing_included(self):
        teams = list('ABCDEF')
        res = pairing.choose_matchups(teams, {t: 3 for t in teams}, required=[('A', 'B')])
        self.assertIn(('A', 'B'), res.matchups)
        self.assertEqual(len(res.matchups), 9)

    def test_avoid_league_history(self):
        teams = list('ABCD')
        history = {frozenset('AB'): 1, frozenset('CD'): 1}
        res = pairing.choose_matchups(teams, {t: 1 for t in teams}, history=history,
                                      policy=pairing.POLICY_AVOID_LEAGUE)
        pairs = {frozenset(m) for m in res.matchups}
        self.assertNotIn(frozenset('AB'), pairs)
        self.assertNotIn(frozenset('CD'), pairs)

    def test_round_robin_every_pair_once(self):
        rounds = pairing.round_robin_rounds(list('ABCDE'))
        pairs = [frozenset(p) for r in rounds for p in r]
        self.assertEqual(len(pairs), 10)
        self.assertEqual(len(set(pairs)), 10)


class SchedulerTests(TestCase):
    def specs(self, matchups):
        return [scheduler.MatchSpec(i, frozenset(m)) for i, m in enumerate(matchups)]

    def test_no_overlaps_and_all_placed(self):
        res = pairing.choose_matchups(list('ABCDEF'), {t: 3 for t in 'ABCDEF'})
        out = scheduler.assign_slots(self.specs(res.matchups), courts=4, slots=6)
        self.assertTrue(out.complete)
        placed = [(k, frozenset(res.matchups[k]), s, c) for k, (s, c) in out.placements.items()]
        self.assertEqual(scheduler.find_conflicts(placed, 4, 6), [])

    def test_round_robin_one_court(self):
        rr = [p for r in pairing.round_robin_rounds(list('ABCD')) for p in r]
        self.assertEqual(len(rr), 6)
        one_hour = scheduler.assign_slots(self.specs(rr), courts=1, slots=3)
        self.assertEqual(len(one_hour.placements), 3)
        self.assertEqual(len(one_hour.unplaced), 3)   # reported, not dropped
        two_hours = scheduler.assign_slots(self.specs(rr), courts=1, slots=6)
        self.assertTrue(two_hours.complete)

    def test_rest_respected(self):
        rr = [p for r in pairing.round_robin_rounds(list('ABCD')) for p in r]
        out = scheduler.assign_slots(self.specs(rr), courts=2, slots=6, rest_slots=1)
        self.assertTrue(out.complete)
        placed = [(k, frozenset(rr[k]), s, c) for k, (s, c) in out.placements.items()]
        self.assertEqual(scheduler.find_conflicts(placed, 2, 6, rest_slots=1), [])

    def test_shared_person_across_divisions_never_overlaps(self):
        # 'pat' plays in two divisions; both matches cannot share a slot.
        specs = [scheduler.MatchSpec('d1', frozenset({'t1', 't2', 'pat'})),
                 scheduler.MatchSpec('d2', frozenset({'t9', 't8', 'pat'}))]
        out = scheduler.assign_slots(specs, courts=4, slots=2)
        self.assertNotEqual(out.placements['d1'][0], out.placements['d2'][0])

    def test_conflict_detection(self):
        placed = [('m1', frozenset('AB'), 0, 1), ('m2', frozenset('AC'), 0, 1)]
        kinds = {c.kind for c in scheduler.find_conflicts(placed, 2, 3)}
        self.assertEqual(kinds, {'overlap', 'court'})


class RotationTests(TestCase):
    def test_eight_players_two_courts_seven_rounds(self):
        players = [f'P{i}' for i in range(1, 9)]
        rounds = rotation.full_partner_rotation(players)
        self.assertEqual(len(rounds), 7)
        partners = Counter()
        for r in rounds:
            self.assertEqual(len(r.matches), 2)
            seen = [p for m in r.matches for side in m for p in side]
            self.assertEqual(sorted(seen), sorted(players))
            for m in r.matches:
                for a, b in m:
                    partners[frozenset((a, b))] += 1
        self.assertEqual(len(partners), 28)
        self.assertTrue(all(c == 1 for c in partners.values()))
        for a, b in combinations(players, 2):
            self.assertEqual(partners[frozenset((a, b))], 1)
        check = rotation.check_rotation(8, courts=2, slots=7, slot_minutes=20)
        self.assertTrue(check.fits)

    def test_five_players_sit_out_once(self):
        rounds = rotation.full_partner_rotation(list('ABCDE'))
        self.assertEqual(len(rounds), 5)
        outs = Counter(p for r in rounds for p in r.sitting_out)
        self.assertEqual(set(outs.values()), {1})

    def test_impossible_roster_explained(self):
        chk = rotation.check_rotation(6, courts=2, slots=10, slot_minutes=20)
        self.assertFalse(chk.possible)
        self.assertIn('impossible with 6 players', chk.messages[0])
        self.assertEqual({s.get('players') for s in chk.suggestions if s['kind'] == 'roster'}, {5, 8})

    def test_time_window_too_short(self):
        chk = rotation.check_rotation(8, courts=2, slots=6, slot_minutes=20)
        self.assertTrue(chk.possible)
        self.assertFalse(chk.fits)
        self.assertEqual(chk.suggestions[0]['minutes'], 20)

    def test_partial_scramble_even_spread(self):
        players = [f'P{i}' for i in range(10)]
        rounds = rotation.scramble_matches(players, total_matches=5)
        games = Counter(p for r in rounds for m in r.matches for s in m for p in s)
        self.assertEqual(sum(games.values()), 20)
        self.assertLessEqual(max(games.values()) - min(games.values()), 1)


class StandingsTests(TestCase):
    def test_correction_replaces_rather_than_adds(self):
        r = standings.MatchResult(1, ('A',), ('B',), 11, 5)
        rows = standings.compute_standings(['A', 'B'], [r])
        self.assertEqual((rows[0].participant, rows[0].wins, rows[0].played), ('A', 1, 1))
        r.score_a, r.score_b = 7, 11   # corrected
        rows = standings.compute_standings(['A', 'B'], [r])
        self.assertEqual((rows[0].participant, rows[0].wins, rows[0].played), ('B', 1, 1))

    def test_points_basis(self):
        res = [standings.MatchResult(1, ('A',), ('B',), 11, 9),
               standings.MatchResult(2, ('C',), ('B',), 3, 11),
               standings.MatchResult(3, ('A',), ('C',), 11, 2)]
        by_points = standings.compute_standings('ABC', res, basis='points')
        self.assertEqual([r.participant for r in by_points], ['A', 'B', 'C'])
        self.assertEqual(by_points[1].points_for, 20)

    def test_head_to_head_breaks_two_way_tie(self):
        res = [standings.MatchResult(1, ('A',), ('B',), 11, 9),
               standings.MatchResult(2, ('B',), ('C',), 11, 0),
               standings.MatchResult(3, ('C',), ('A',), 11, 9)]
        rows = standings.compute_standings('ABC', res)
        # circular head-to-head, so point differential decides
        self.assertEqual(rows[0].participant, 'B')
        self.assertFalse(any(r.unresolved for r in rows))

    def test_unresolved_tie_and_override(self):
        res = [standings.MatchResult(1, ('A',), ('C',), 11, 5),
               standings.MatchResult(2, ('B',), ('D',), 11, 5)]
        rows = standings.compute_standings('ABCD', res)
        self.assertTrue(rows[0].unresolved)
        self.assertEqual(set(rows[0].tied_with), {'A', 'B'})
        rows = standings.compute_standings('ABCD', res, overrides=[['B', 'A']])
        self.assertEqual([r.participant for r in rows[:2]], ['B', 'A'])
        self.assertFalse(rows[0].unresolved)

    def test_forfeit_counts_as_win(self):
        r = standings.MatchResult(1, ('A',), ('B',), forfeit_winner='B', forfeit_points=11)
        rows = {row.participant: row for row in standings.compute_standings('AB', [r])}
        self.assertEqual(rows['B'].wins, 1)
        self.assertEqual(rows['A'].forfeits, 1)

    def test_scramble_individual_credit(self):
        r = standings.MatchResult(1, ('P1', 'P2'), ('P3', 'P4'), 11, 8)
        rows = {row.participant: row for row in standings.compute_standings(['P1', 'P2', 'P3', 'P4'], [r])}
        self.assertEqual(rows['P2'].wins, 1)
        self.assertEqual(rows['P4'].points_against, 11)


class PlayoffTests(TestCase):
    def test_bracket_order(self):
        self.assertEqual(playoffs.first_round_pairs(4), [(1, 4), (2, 3)])
        self.assertEqual(playoffs.first_round_pairs(8), [(1, 8), (4, 5), (2, 7), (3, 6)])
        self.assertEqual(playoffs.next_position(1, 1), (2, 0, 'B'))

    def test_qualification_tie_detected(self):
        res = [standings.MatchResult(1, ('A',), ('C',), 11, 5),
               standings.MatchResult(2, ('B',), ('D',), 11, 5)]
        rows = standings.compute_standings('ABCD', res)
        self.assertEqual(set(playoffs.qualification_tie(rows, 1)), {'A', 'B'})
        self.assertIsNone(playoffs.qualification_tie(rows, 2))
