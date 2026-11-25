"""Scores and permissions, withdrawals/substitutions, and the tournament flow."""
from datetime import time

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from events.models import Division, Entry, Event, EventRole, Match, MatchLineup
from events.services import playoffs, roster, scheduling, scoring
from events.services.standings import division_standings
from .factories import add_role, add_teams, make_division, make_event, make_meeting, make_user


def row_for(rows, entry):
    return next(r for r in rows if r.participant == entry.pk)


class ScoringPermissionTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, status=Event.STATUS_LIVE)
        self.div = make_division(self.event, capacity=4)
        self.teams = add_teams(self.div, 4)
        self.w1 = make_meeting(self.event, 1, matches_per_entry=1)
        self.w2 = make_meeting(self.event, 2, matches_per_entry=1)
        for w in (self.w1, self.w2):
            scheduling.generate_meeting(w)
            scheduling.publish_meeting(w)
        self.match = self.w1.matches.first()
        self.scorekeeper = make_user('keeper')
        add_role(self.event, self.scorekeeper, EventRole.SCOREKEEPER)
        self.spectator = make_user('spec')

    def url(self, m=None):
        return reverse('events:match_score', args=[(m or self.match).pk])

    def test_scorekeeper_score_updates_weekly_and_season_and_correction_not_double_counted(self):
        self.client.force_login(self.scorekeeper)
        resp = self.client.post(self.url(), {'score_a': 11, 'score_b': 7})
        self.assertEqual(resp.status_code, 302)
        a = self.match.a1
        weekly = row_for(division_standings(self.div, meeting=self.w1), a)
        season = row_for(division_standings(self.div), a)
        self.assertEqual((weekly.wins, weekly.points_for), (1, 11))
        self.assertEqual((season.wins, season.played, season.points_for, season.points_against), (1, 1, 11, 7))
        # Correction flips the result; the match is still counted once.
        self.client.post(self.url(), {'score_a': 9, 'score_b': 11})
        season = row_for(division_standings(self.div), a)
        weekly = row_for(division_standings(self.div, meeting=self.w1), a)
        self.assertEqual((season.played, season.wins, season.losses, season.points_for), (1, 0, 1, 9))
        self.assertEqual((weekly.played, weekly.losses), (1, 1))
        self.assertEqual(self.match.audits.count(), 2)
        # Week 2 table is unaffected by Week 1 scores.
        self.assertEqual(row_for(division_standings(self.div, meeting=self.w2), a).played, 0)

    def test_spectator_cannot_change_scores(self):
        self.client.force_login(self.spectator)
        resp = self.client.post(self.url(), {'score_a': 11, 'score_b': 0})
        self.assertEqual(resp.status_code, 403)
        self.match.refresh_from_db()
        self.assertEqual(self.match.status, Match.SCHEDULED)
        anon = self.client_class()
        self.assertEqual(anon.post(self.url(), {'score_a': 11, 'score_b': 0}).status_code, 403)
        page = self.client.get(reverse('events:schedule', args=[self.event.slug]))
        self.assertNotContains(page, 'Enter score')

    def test_player_scoring_toggle_enforced_on_server(self):
        player = self.match.a1.player1
        opponent_match = self.match
        self.client.force_login(player)
        self.event.player_scoring = False
        self.event.save()
        resp = self.client.post(self.url(opponent_match), {'score_a': 11, 'score_b': 4})
        self.assertEqual(resp.status_code, 403)
        self.event.player_scoring = True
        self.event.save()
        resp = self.client.post(self.url(opponent_match), {'score_a': 11, 'score_b': 4})
        self.assertEqual(resp.status_code, 302)
        self.match.refresh_from_db()
        self.assertEqual(self.match.status, Match.COMPLETED)
        # Players cannot score someone else's match, or overwrite a recorded one.
        other = next(m for m in self.w1.matches.all() if not m.has_user(player))
        self.assertEqual(self.client.post(self.url(other), {'score_a': 11, 'score_b': 1}).status_code, 403)
        self.assertEqual(self.client.post(self.url(), {'score_a': 0, 'score_b': 11}).status_code, 403)
        # ...but they can dispute it.
        self.client.post(reverse('events:match_dispute', args=[self.match.pk]), {'note': 'was 11-6'})
        self.match.refresh_from_db()
        self.assertTrue(self.match.disputed)

    def test_tie_scores_rejected(self):
        with self.assertRaises(scoring.ScoreError):
            scoring.record_score(self.match, self.director, 10, 10)

    def test_scorekeeper_cannot_manage(self):
        self.client.force_login(self.scorekeeper)
        self.assertEqual(self.client.get(reverse('events:org_courts', args=[self.event.slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse('events:org_event', args=[self.event.slug])).status_code, 404)
        self.assertEqual(self.client.post(reverse('events:org_meeting_generate', args=[self.event.slug, 1])).status_code, 404)

    def test_scorekeeper_role_is_per_event(self):
        other = make_event(self.director, name='Other Event', status=Event.STATUS_LIVE)
        d = make_division(other, capacity=2)
        add_teams(d, 2, prefix='o')
        w = make_meeting(other, 1, matches_per_entry=1)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        with self.assertRaises(PermissionDenied):
            scoring.record_score(w.matches.first(), self.scorekeeper, 11, 2)

    def test_coadmin_can_manage(self):
        co = make_user('co')
        add_role(self.event, co, EventRole.COADMIN)
        self.client.force_login(co)
        self.assertEqual(self.client.get(reverse('events:org_event', args=[self.event.slug])).status_code, 200)

    def test_unpublished_schedule_hidden_from_players(self):
        w3 = make_meeting(self.event, 3, matches_per_entry=1)
        scheduling.generate_meeting(w3)
        player = self.teams[0].player1
        self.client.force_login(player)
        resp = self.client.get(reverse('events:schedule_meeting', args=[self.event.slug, 3]))
        self.assertEqual(resp.status_code, 404)
        m = w3.matches.filter(lineup__user=player).first()
        self.event.player_scoring = True
        self.event.save()
        self.assertEqual(self.client.post(self.url(m), {'score_a': 11, 'score_b': 2}).status_code, 403)


class WithdrawalTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, status=Event.STATUS_LIVE)
        self.div = make_division(self.event, capacity=4)
        self.teams = add_teams(self.div, 4)
        self.w = make_meeting(self.event, 1, rule='rr1')
        scheduling.generate_meeting(self.w)
        scheduling.publish_meeting(self.w)

    def test_withdraw_after_one_match_keeps_result_and_resolves_future(self):
        leaving = self.teams[0]
        played = Match.objects.filter(meeting=self.w).filter(a1=leaving).first() or \
            Match.objects.filter(meeting=self.w, b1=leaving).first()
        side = 'A' if played.a1_id == leaving.pk else 'B'
        scoring.record_score(played, self.director, 11 if side == 'A' else 5, 5 if side == 'A' else 11)
        original_players = sorted(played.lineup.values_list('user_id', flat=True))

        self.client.force_login(self.director)
        preview = self.client.get(reverse('events:org_withdraw', args=[self.event.slug, leaving.pk]))
        self.assertEqual(len(preview.context['completed']), 1)
        future = preview.context['future']
        self.assertEqual(len(future), 2)
        data = {f'm{future[0].pk}': 'forfeit', f'm{future[1].pk}': 'cancel'}
        self.client.post(reverse('events:org_withdraw', args=[self.event.slug, leaving.pk]), data)

        leaving.refresh_from_db()
        self.assertEqual(leaving.status, Entry.WITHDRAWN)
        played.refresh_from_db()
        self.assertEqual(played.status, Match.COMPLETED)
        self.assertEqual(sorted(played.lineup.values_list('user_id', flat=True)), original_players)
        f0, f1 = (Match.objects.get(pk=m.pk) for m in future)
        self.assertEqual(f0.status, Match.FORFEIT)
        self.assertEqual(f1.status, Match.CANCELLED)
        row = row_for(division_standings(self.div), leaving)
        self.assertEqual((row.played, row.wins, row.losses), (2, 1, 1))   # real win + forfeit loss
        self.assertEqual(self.div.spots_remaining, 1)

    def test_substitution_preserves_completed_lineup(self):
        team = self.teams[1]
        done = Match.objects.filter(meeting=self.w, a1=team).first() or Match.objects.filter(meeting=self.w, b1=team).first()
        scoring.record_score(done, self.director, 11, 4)
        old_partner = team.player2
        sub = make_user('sub', 'Sub Stitute')
        preview = roster.substitute_preview(team, 'player2', 'sub@test.example')
        self.assertEqual(len(preview['future']), 2)
        self.assertEqual(len(preview['completed']), 1)
        roster.substitute(team, 'player2', 'sub@test.example', self.director)
        self.assertTrue(MatchLineup.objects.filter(match=done, user=old_partner).exists())
        self.assertFalse(MatchLineup.objects.filter(match=done, user=sub).exists())
        for m in preview['future']:
            self.assertTrue(MatchLineup.objects.filter(match=m, user=sub).exists())
            self.assertFalse(MatchLineup.objects.filter(match=m, user=old_partner).exists())

    def test_forfeit_vs_cancel_vs_reschedule_are_distinct(self):
        m1, m2, m3 = list(self.w.matches.all())[:3]
        scoring.record_forfeit(m1, self.director, 'A')
        self.client.force_login(self.director)
        free_slot = max(self.w.matches.values_list('slot_index', flat=True)) + 1
        resp = self.client.post(reverse('events:org_match_edit', args=[self.event.slug, m3.pk]), {
            'slot_index': free_slot, 'court': 1, 'a1': m3.a1_id, 'b1': m3.b1_id, 'reschedule_note': ''})
        self.assertEqual(resp.status_code, 302)
        m1.refresh_from_db(), m3.refresh_from_db()
        self.assertEqual((m1.status, m1.winner_side), (Match.FORFEIT, 'A'))
        self.assertTrue(m3.was_rescheduled)
        self.assertIn('Moved from', m3.reschedule_note)
        self.assertEqual(m3.status, Match.SCHEDULED)


class TournamentFlowTests(TestCase):
    def test_round_robin_to_reviewed_seeds_to_winner(self):
        director = make_user('director', organizer=True)
        event = make_event(director, kind='tournament', status=Event.STATUS_LIVE)
        div = make_division(event, capacity=4, playoff_size=4, category='mens')
        teams = add_teams(div, 4)
        w = make_meeting(event, 1, courts=2, start=time(9), end=time(12), rule='rr1')
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.assertEqual(w.matches.count(), 6)
        # Team strength = index: lower index always wins, except T2 beats T1 -> tie for 1st... keep clear order
        rank = {t.pk: i for i, t in enumerate(teams)}
        for m in w.matches.all():
            a_wins = rank[m.a1_id] < rank[m.b1_id]
            scoring.record_score(m, director, 11 if a_wins else 6, 6 if a_wins else 11)
        state = playoffs.seeding_state(div)
        self.assertEqual([e.pk for e in state['proposed']], [t.pk for t in teams])
        self.assertEqual(state['qualification_tie'], [])

        self.client.force_login(director)
        page = self.client.get(reverse('events:org_playoffs', args=[event.slug, div.pk]))
        self.assertContains(page, 'Publish seeds')
        # Director reviews and swaps seeds 3 and 4 before publishing.
        order = [teams[0].pk, teams[1].pk, teams[3].pk, teams[2].pk]
        self.client.post(reverse('events:org_playoffs', args=[event.slug, div.pk]),
                         {'action': 'publish', 'seed': order})
        div.refresh_from_db()
        self.assertTrue(div.seeds_published)
        semis = list(div.matches.filter(stage=Match.PLAYOFF, playoff_round=1).order_by('bracket_position'))
        self.assertEqual([(m.a1_id, m.b1_id) for m in semis], [(order[0], order[3]), (order[1], order[2])])
        final = div.matches.get(stage=Match.PLAYOFF, playoff_round=2)
        self.assertIsNone(final.a1_id)
        scoring.record_score(semis[0], director, 11, 3)
        scoring.record_score(semis[1], director, 4, 11)
        final.refresh_from_db()
        self.assertEqual((final.a1_id, final.b1_id), (order[0], order[2]))
        scoring.record_score(final, director, 9, 11)
        div.refresh_from_db()
        self.assertEqual(div.champion_id, order[2])
        self.assertTrue(div.finished)
        resp = self.client.get(reverse('events:standings', args=[event.slug]) + f'?division={div.pk}')
        self.assertContains(resp, 'Champion')
        # Seeds cannot be published twice.
        with self.assertRaises(playoffs.PlayoffError):
            playoffs.publish_seeds(div, order)

    def test_qualification_tie_must_be_resolved_before_seeding(self):
        director = make_user('director', organizer=True)
        event = make_event(director, kind='tournament')
        div = make_division(event, capacity=4, playoff_size=2)
        teams = add_teams(div, 4)
        w = make_meeting(event, 1, rule='rr1')
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        t0, t1, t2, t3 = (t.pk for t in teams)
        beats = {(t0, t1), (t0, t2), (t0, t3), (t1, t2), (t2, t3), (t3, t1)}  # T1/T2/T3 go round in a circle
        for m in w.matches.all():
            a_wins = (m.a1_id, m.b1_id) in beats
            scoring.record_score(m, director, 11 if a_wins else 5, 5 if a_wins else 11)
        state = playoffs.seeding_state(div)
        # Three teams tied 1–2 with identical points for the second playoff place.
        self.assertEqual(len(state['qualification_tie']), 3)
        with self.assertRaises(playoffs.PlayoffError):
            playoffs.publish_seeds(div, [e.pk for e in state['proposed']])
        playoffs.resolve_tie(div, state['qualification_tie_ids'])
        state = playoffs.seeding_state(div)
        self.assertEqual(state['qualification_tie'], [])
        playoffs.publish_seeds(div, [e.pk for e in state['proposed']])
        self.assertTrue(Division.objects.get(pk=div.pk).seeds_published)

    def test_finish_on_leaderboard_without_playoff(self):
        director = make_user('director', organizer=True)
        event = make_event(director, kind='tournament')
        div = make_division(event, capacity=3, playoff_size=0)
        teams = add_teams(div, 3)
        w = make_meeting(event, 1, rule='rr1')
        scheduling.generate_meeting(w)
        rank = {t.pk: i for i, t in enumerate(teams)}
        for m in w.matches.all():
            a_wins = rank[m.a1_id] < rank[m.b1_id]
            scoring.record_score(m, director, 11 if a_wins else 2, 2 if a_wins else 11)
        playoffs.finish_with_leaderboard(div)
        self.assertEqual(Division.objects.get(pk=div.pk).champion_id, teams[0].pk)
