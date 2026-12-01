"""Tie-break rules and decisions, moving and cancelling matches, event details, team names."""
from datetime import time

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from competition.standings import MatchResult, compute_standings, ranking_rules
from events.models import Division, Entry, Event, Match, Meeting
from events.services import match_changes, players, playoffs, proposals, registration, roster, scheduling, scoring
from events.services.player_stats import stats_for
from events.services.standings import division_standings
from .factories import PASSWORD, add_role, add_teams, make_division, make_event, make_meeting, make_user
from .test_reliability import add_match, day


class TieBreakTests(SimpleTestCase):
    def games(self, *rows):
        return [MatchResult(i, (a,), (b,), x, y) for i, (a, b, x, y) in enumerate(rows)]

    def test_labels_in_order_when_two_steps_separate_a_group(self):
        # A, B, C: one win and one loss each against outsiders, plus A and B each beat C (and lost once more).
        games = self.games(('A', 'C', 11, 9), ('B', 'C', 11, 9), ('P', 'A', 11, 0), ('P', 'B', 11, 5),
                           ('C', 'P', 11, 0), ('Q', 'A', 11, 10), ('Q', 'B', 11, 10))
        rows = {r.participant: r for r in compute_standings('ABCPQ', games, basis='wins', tiebreakers=['h2h_wins', 'diff', 'scored'])}
        self.assertEqual([rows[p].wins for p in 'ABC'], [1, 1, 1])
        self.assertEqual({rows[p].losses for p in 'ABC'}, {2})
        self.assertEqual(rows['C'].tiebreak_note, 'head-to-head')
        self.assertEqual(rows['B'].tiebreak_note, 'head-to-head, then point differential')
        self.assertEqual(rows['A'].tiebreak_note, 'head-to-head, then point differential')
        self.assertTrue(rows['A'].diff < rows['C'].diff and rows['A'].rank < rows['C'].rank)

    def test_rules_in_words_match_the_basis_and_format(self):
        self.assertEqual(ranking_rules('wins', ['h2h_wins', 'diff', 'scored'], True), [
            'Most wins', 'Fewest losses', 'Head-to-head wins among the tied teams',
            'Point differential (points scored minus points conceded)', 'Total points scored', 'Director decision'])
        self.assertEqual(ranking_rules('points', None, False), [
            'Most points scored', 'Win-loss record', 'Point differential (points scored minus points conceded)', 'Director decision'])


class DecisionTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, kind='tournament')
        self.div = make_division(self.event, capacity=8, playoff_size=0)
        self.teams = add_teams(self.div, 4)
        self.week = make_meeting(self.event, 1)
        self.slot = 0
        self.result(0, 2)
        self.result(1, 3)
        playoffs.resolve_tie(self.div, [self.teams[1].pk, self.teams[0].pk])
        self.client.login(username=self.director.username, password=PASSWORD)

    def result(self, a, b, sa=11, sb=5):
        m = add_match(self.week, self.div, self.teams[a], self.teams[b], self.slot, 1)
        self.slot += 1
        scoring.record_score(m, self.director, sa, sb)
        return m

    def page(self):
        return self.client.get(reverse('events:org_playoffs', args=[self.event.slug, self.div.pk]))

    def test_decision_counts_while_results_stay(self):
        self.assertEqual(playoffs.seeding_state(self.div)['top_tie'], [])
        self.assertEqual(division_standings(self.div)[0].entry, self.teams[1])
        self.assertNotContains(self.page(), 'no longer counts')

    def test_same_teams_tying_again_later_must_be_decided_again(self):
        self.result(0, 3)
        self.result(1, 2)
        self.assertEqual(len(playoffs.seeding_state(self.div)['top_tie']), 2)
        self.assertContains(self.page(), 'no longer counts')
        playoffs.resolve_tie(self.div, [self.teams[0].pk, self.teams[1].pk])
        self.assertEqual(division_standings(self.div)[0].entry, self.teams[0])
        self.assertNotContains(self.page(), 'no longer counts')

    def test_other_teams_results_do_not_expire_it(self):
        self.result(2, 3)
        self.assertEqual(playoffs.seeding_state(self.div)['top_tie'], [])

    def test_corrected_score_expires_it(self):
        m = self.week.matches.first()
        scoring.record_score(m, self.director, 11, 4)
        scoring.record_score(self.week.matches.last(), self.director, 11, 4)
        self.assertEqual(len(playoffs.seeding_state(self.div)['top_tie']), 2)

    def test_weekly_table_does_not_use_the_season_decision(self):
        rows = division_standings(self.div, self.week)
        self.assertTrue(rows[0].unresolved)

    def test_decisions_saved_before_this_rule_still_work(self):
        self.div.tie_overrides = [[self.teams[1].pk, self.teams[0].pk]]
        self.div.save()
        self.assertEqual(division_standings(self.div)[0].entry, self.teams[1])
        self.assertEqual(self.page().status_code, 200)

    def test_rules_are_shown_to_players_and_the_director(self):
        Meeting.objects.filter(pk=self.week.pk).update(status=Meeting.PUBLISHED)
        public = self.client.get(reverse('events:standings', args=[self.event.slug]))
        for page in (public, self.page()):
            self.assertContains(page, 'How teams are ranked and ties are broken')
            self.assertContains(page, 'Head-to-head record among the tied teams')

    def test_scramble_rules_leave_out_head_to_head(self):
        make_division(self.event, fmt=Division.SCRAMBLE, capacity=8, level='advanced')
        d = self.event.divisions.get(format=Division.SCRAMBLE)
        r = self.client.get(reverse('events:standings', args=[self.event.slug]) + f'?division={d.pk}')
        self.assertNotContains(r, 'Head-to-head record among')


class Base(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, capacity=8)
        self.teams = add_teams(self.div, 6)
        self.w1 = self.week(1, 2)
        self.w2 = self.week(2, 9)
        self.client.login(username=self.director.username, password=PASSWORD)

    def week(self, number, offset, publish=True):
        w = make_meeting(self.event, number, day=day(offset), matches_per_entry=2)
        scheduling.generate_meeting(w)
        if publish:
            scheduling.publish_meeting(w)
        return Meeting.objects.get(pk=w.pk)

    def match(self, meeting=None):
        return (meeting or self.w1).matches.order_by('slot_index', 'court').first()

    def url(self, name, m):
        return reverse(f'events:{name}', args=[self.event.slug, m.pk])

    def player(self, m):
        return m.a1.player1

    def me(self, user):
        self.client.login(username=user.username, password=PASSWORD)
        return self.client.get(reverse('events:me', args=[self.event.slug]))


class MoveTests(Base):
    def free(self, meeting):
        busy = set(meeting.matches.values_list('slot_index', flat=True))
        return next(s for s in range(meeting.slot_count) if s not in busy)

    def move(self, m, target, slot=None, court=1):
        slot = self.free(target) if slot is None else slot
        return self.client.post(self.url('org_match_edit', m), {
            'to': target.number, 'slot_index': slot, 'court': court, 'reschedule_note': ''}, follow=True)

    def new_date(self, m, **kw):
        return self.client.post(self.url('org_match_move', m),
                                {'date': day(5).isoformat(), 'start_time': '19:00', 'court': '1'} | kw, follow=True)

    def test_moving_to_another_published_week(self):
        m = self.match()
        old = scheduling.fmt_time(m.start_time)
        r = self.move(m, self.w2)
        self.assertContains(r, 'Match moved to Week 2')
        m.refresh_from_db()
        self.assertEqual(m.meeting, self.w2)
        self.assertEqual(m.start_time, self.w2.slot_time(m.slot_index))
        self.assertTrue(m.was_rescheduled)
        self.assertIn(f'{self.w1.date:%b} {self.w1.date.day} {old}', m.reschedule_note)
        self.assertEqual(self.w1.matches.count(), 5)
        self.assertEqual(m.audits.first().action, 'moved')

    def test_players_see_the_new_date(self):
        m = self.match()
        user = self.player(m)
        self.move(m, self.w2)
        page = self.me(user)
        self.assertContains(page, 'Rescheduled')
        self.assertIn(m, page.context['matches'])

    def test_a_clash_on_the_new_date_is_refused(self):
        m = self.match()
        taken = self.match(self.w2)
        r = self.move(m, self.w2, taken.slot_index, taken.court)
        self.assertContains(r, 'Not saved')
        m.refresh_from_db()
        self.assertEqual((m.meeting, m.was_rescheduled), (self.w1, False))

    def test_time_and_court_are_required(self):
        m = self.match()
        self.client.post(self.url('org_match_edit', m), {'to': 2, 'slot_index': '', 'court': '', 'reschedule_note': ''})
        m.refresh_from_db()
        self.assertEqual(m.meeting, self.w1)

    def test_teams_cannot_be_changed_while_moving(self):
        m = self.match()
        a = m.a1_id
        self.client.post(self.url('org_match_edit', m), {'to': 2, 'slot_index': self.free(self.w2), 'court': 1,
                                                         'a1': self.teams[-1].pk, 'b1': self.teams[-2].pk, 'reschedule_note': ''})
        m.refresh_from_db()
        self.assertEqual((m.meeting, m.a1_id), (self.w2, a))

    def test_a_match_players_can_see_never_moves_out_of_sight(self):
        draft = self.week(3, 16, publish=False)
        m = self.match()
        self.assertEqual(self.move(m, draft).status_code, 404)
        self.assertNotContains(self.client.get(self.url('org_match_move', m)), 'Week 3')

    def test_past_and_completed_dates_are_not_offered(self):
        past = make_meeting(self.event, 4, day=day(-3))
        Meeting.objects.filter(pk=past.pk).update(status=Meeting.PUBLISHED)
        Meeting.objects.filter(pk=self.w2.pk).update(status=Meeting.COMPLETED)
        self.assertEqual(list(match_changes.move_targets(self.match())), [])
        draft = self.week(3, 16, publish=False)
        self.assertEqual(list(match_changes.move_targets(self.match(draft))), [self.w1])      # nor for a draft match

    def test_a_draft_match_may_move_anywhere_and_appears_when_published(self):
        draft = self.week(3, 16, publish=False)
        m = self.match(draft)
        self.move(m, self.w2)
        m.refresh_from_db()
        self.assertEqual((m.meeting, m.was_rescheduled), (self.w2, False))

    def test_new_date_holds_only_that_match_and_is_visible(self):
        m = self.match()
        user = self.player(m)
        self.assertContains(self.new_date(m), 'Match moved to Make-up')
        m.refresh_from_db()
        self.assertEqual((m.meeting.date, m.start_time, m.court, m.meeting.status), (day(5), time(19), 1, Meeting.PUBLISHED))
        self.assertEqual(m.meeting.matches.count(), 1)
        self.assertIn('Moved from', m.reschedule_note)
        self.assertIn(m, self.me(user).context['matches'])

    def test_previewing_a_make_up_date_invents_no_matches(self):
        m = self.match()
        self.new_date(m)
        m.refresh_from_db()
        self.client.get(reverse('events:org_meeting', args=[self.event.slug, m.meeting.number]))
        self.assertEqual(len(proposals.propose(m.meeting)['matches']), 1)
        self.assertEqual(m.meeting.matches.count(), 1)

    def test_new_date_is_refused_when_it_clashes_past_or_too_late(self):
        m = self.match()
        other = self.match(self.w2)
        before = self.event.meetings.count()
        same_team = next(x for x in self.w2.matches.all() if m.a1_id in x.entry_ids())
        for bad in ({'date': self.w2.date.isoformat(), 'start_time': same_team.start_time.strftime('%H:%M'), 'court': '4'},
                    {'date': self.w2.date.isoformat(), 'start_time': other.start_time.strftime('%H:%M'), 'court': other.court},
                    {'date': day(-1).isoformat()}, {'start_time': '23:55'}, {'court': '9'}, {'court': '0'}):
            self.new_date(m, **bad)
            m.refresh_from_db()
            self.assertEqual(m.meeting, self.w1)
        self.assertEqual(self.event.meetings.count(), before)
        self.assertContains(self.new_date(m, court='9'), 'Week 1 uses 4 court(s)')

    def test_played_or_cancelled_matches_cannot_move(self):
        m, other = list(self.w1.matches.all())[:2]
        scoring.record_score(m, self.director, 11, 3)
        match_changes.cancel(other, self.director)
        for x in (m, other):
            self.move(x, self.w2)
            self.new_date(x)
            x.refresh_from_db()
            self.assertEqual(x.meeting, self.w1)

    def test_scorekeepers_and_players_cannot_move_or_cancel(self):
        m = self.match()
        scorer = make_user('scorer')
        add_role(self.event, scorer)
        for u in (scorer, self.player(m), make_user('stranger')):
            self.client.login(username=u.username, password=PASSWORD)
            self.assertEqual(self.new_date(m).status_code, 404)
            self.assertEqual(self.move(m, self.w2).status_code, 404)
            self.assertEqual(self.client.post(self.url('org_match_cancel', m)).status_code, 404)
        m.refresh_from_db()
        self.assertEqual((m.meeting, m.status), (self.w1, Match.SCHEDULED))

    def test_second_move_updates_the_note_players_see(self):
        m = self.match()
        self.move(m, self.w2)
        m.refresh_from_db()
        first = m.reschedule_note
        self.new_date(m)
        m.refresh_from_db()
        self.assertNotEqual(m.reschedule_note, first)
        self.assertIn(f'{self.w2.date:%b} {self.w2.date.day}', m.reschedule_note)

    def test_a_typed_note_is_kept(self):
        m = self.match()
        self.client.post(self.url('org_match_edit', m), {'to': 2, 'slot_index': self.free(self.w2), 'court': 1,
                                                         'reschedule_note': 'Rain delay'})
        m.refresh_from_db()
        self.assertEqual(m.reschedule_note, 'Rain delay')

    def test_playoff_rounds_stay_in_order(self):
        event = make_event(self.director, kind='tournament', name='Cup')
        div = make_division(event, capacity=4, playoff_size=4)
        teams = add_teams(div, 4, prefix='c')
        w = make_meeting(event, 1, rule='rr1', end=time(23))
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        for m in w.matches.all():
            a = m.a1.spot < m.b1.spot
            scoring.record_score(m, self.director, 11 if a else 1, 1 if a else 11)
        playoffs.publish_seeds(div, [t.pk for t in teams])
        semi, _, final = div.matches.filter(stage=Match.PLAYOFF).order_by('playoff_round', 'bracket_position')

        def put(m, slot):
            data = {'slot_index': slot, 'court': 4, 'reschedule_note': ''}
            data |= {k: getattr(m, f'{k}_id') for k in ('a1', 'b1') if getattr(m, f'{k}_id')}
            return self.client.post(reverse('events:org_match_edit', args=[event.slug, m.pk]), data)
        self.assertContains(put(final, semi.slot_index), 'must be after')
        self.assertContains(put(semi, final.slot_index), 'must be before')
        self.assertEqual(put(final, final.slot_index + 1).status_code, 302)
        self.assertEqual(Match.objects.get(pk=semi.pk).a1, semi.a1)


class CancelTests(Base):
    def cancel(self, m, action='cancel', **kw):
        return self.client.post(self.url('org_match_cancel', m), {'action': action, 'note': 'Rain'} | kw, follow=True)

    def test_players_see_it_cancelled_with_the_reason(self):
        m = self.match()
        user = self.player(m)
        self.assertContains(self.cancel(m), 'Players see it as cancelled')
        self.assertContains(self.client.get(reverse('events:schedule_meeting', args=[self.event.slug, 1])), 'Cancelled: Rain')
        page = self.me(user)
        self.assertContains(page, 'Cancelled:')
        self.assertContains(page, 'Rain')
        self.assertNotEqual(page.context['info']['match'], m)

    def test_it_is_not_called_a_bye(self):
        m = self.match()
        user = self.player(m)
        for x in self.w1.matches.all():
            if m.a1_id in x.entry_ids():
                match_changes.cancel(x, self.director)
        info = players.next_match_info(user, self.event)
        self.assertEqual(info['byes'], [])
        self.assertEqual(len(info['cancelled']), 2)
        self.assertEqual(info['match'].meeting, self.w2)
        self.assertNotIn(self.w1, [w for w, _ in self.me(user).context['byes']])

    def test_it_frees_the_court_and_counts_nowhere(self):
        m = self.match()
        a = m.a1
        self.cancel(m)
        add = add_match(self.w1, self.div, m.a1, m.b1, m.slot_index, m.court)
        self.assertFalse([c for c in scheduling.meeting_conflicts(self.w1) if c['hard']])
        add.delete()
        self.assertEqual(next(r for r in division_standings(self.div) if r.entry == a).played, 0)
        self.assertEqual(stats_for(a.player1).played, 0)

    def test_no_score_forfeit_or_clear_on_a_cancelled_match(self):
        m = self.match()
        self.cancel(m)
        m.refresh_from_db()
        with self.assertRaises(scoring.ScoreError):
            scoring.record_score(m, self.director, 11, 2)
        with self.assertRaises(scoring.ScoreError):
            scoring.record_forfeit(m, self.director, 'A')
        with self.assertRaises(scoring.ScoreError):
            scoring.clear_result(m, self.director)
        self.client.post(reverse('events:match_score', args=[m.pk]), {'score_a': 11, 'score_b': 2})
        m.refresh_from_db()
        self.assertEqual(m.status, Match.CANCELLED)

    def test_played_and_playoff_matches_cannot_be_cancelled(self):
        m = self.match()
        scoring.record_score(m, self.director, 11, 2)
        self.cancel(m)
        m.refresh_from_db()
        self.assertEqual(m.status, Match.COMPLETED)
        Match.objects.filter(pk=m.pk).update(stage=Match.PLAYOFF, status=Match.SCHEDULED)
        self.assertContains(self.cancel(m), 'Record a forfeit instead')

    def test_restore_keeps_its_time(self):
        m = self.match()
        self.cancel(m)
        self.assertContains(self.cancel(m, 'restore'), 'Match restored.')
        x = Match.objects.get(pk=m.pk)
        self.assertEqual((x.status, x.slot_index, x.court, x.cancel_note), (Match.SCHEDULED, m.slot_index, m.court, ''))

    def test_restore_into_a_taken_court_waits_for_a_new_time(self):
        m = self.match()
        self.cancel(m)
        others = [t for t in self.teams if t.pk not in m.entry_ids()]
        Match.objects.filter(meeting=self.w1, slot_index=m.slot_index).exclude(pk=m.pk).delete()
        add_match(self.w1, self.div, others[0], others[1], m.slot_index, m.court)
        self.assertContains(self.cancel(m, 'restore'), 'its old time is taken')
        m.refresh_from_db()
        self.assertEqual((m.status, m.slot_index, m.start_time), (Match.SCHEDULED, None, None))
        self.assertFalse([c for c in scheduling.meeting_conflicts(self.w1) if c['kind'] == 'court'])

    def test_restore_is_refused_after_a_withdrawal(self):
        m = self.match()
        self.cancel(m)
        roster.withdraw(m.a1, self.director)
        self.assertContains(self.cancel(m, 'restore'), 'has withdrawn')

    def test_cancelled_match_cannot_be_edited_until_restored(self):
        m = self.match()
        self.cancel(m)
        r = self.client.get(self.url('org_match_edit', m), follow=True)
        self.assertContains(r, 'Restore it first')

    def test_a_cancelled_match_does_not_hold_up_seeding(self):
        for x in self.event.matches.all():
            match_changes.cancel(x, self.director)
        self.assertTrue(playoffs.pool_finished(self.div))

    def test_cancelled_draft_match_stays_private(self):
        draft = self.week(3, 16, publish=False)
        m = self.match(draft)
        user = self.player(m)
        self.cancel(m)
        page = self.me(user)
        self.assertNotIn(m, page.context['matches'])
        self.assertEqual(page.context['info']['cancelled'], [])

    def test_player_cannot_score_a_cancelled_match(self):
        self.event.player_scoring = True
        self.event.save()
        m = self.match()
        user = self.player(m)
        self.cancel(m)
        page = self.me(user)
        self.assertNotContains(page, reverse('events:match_score', args=[m.pk]))
        self.assertEqual(self.client.post(reverse('events:match_score', args=[m.pk]), {'score_a': 11, 'score_b': 1}).status_code, 403)


class EventsPageTests(Base):
    def page(self):
        self.client.logout()
        return self.client.get(reverse('events:public_events'), follow=True)

    def test_list_shows_schedule_divisions_format_and_spots_but_no_match_time(self):
        make_division(self.event, fmt=Division.SCRAMBLE, capacity=8, level='beginner')
        r = self.page()
        for text in ('Week 1 schedule published', self.div.name, 'Fixed doubles', 'Scramble',
                     '2 of 8 team spots left', '8 of 8 player spots left'):
            self.assertContains(r, text)
        self.assertNotContains(r, '6:00 PM')

    def test_next_date_skips_past_weeks(self):
        Meeting.objects.filter(pk=self.w1.pk).update(date=day(-1))
        e = Event.objects.get(pk=self.event.pk)
        self.assertEqual(e.next_meeting, self.w2)

    def test_closed_event_shows_who_joined_instead_of_spots(self):
        Event.objects.filter(pk=self.event.pk).update(registration_status=Event.REG_CLOSED)
        r = self.page()
        self.assertContains(r, '6 teams joined')
        self.assertNotContains(r, 'spots left')

    def test_event_without_dates_still_lists(self):
        self.event.meetings.all().delete()
        self.assertContains(self.page(), self.event.name)


class TeamNameTests(Base):
    def test_email_as_team_name_is_refused_for_players_and_staff(self):
        u, v = make_user('late'), make_user('later')
        for by_staff, who in ((False, u), (True, v)):
            with self.assertRaisesMessage(registration.RegistrationError, 'not an email'):
                registration.register(who, self.div, partner='Guest', team_name='me@home.example', by_staff=by_staff)
            self.assertFalse(Entry.objects.filter(player1=who).exists())

    def test_join_page_explains_and_keeps_the_spot_free(self):
        u = make_user('late')
        self.client.login(username=u.username, password=PASSWORD)
        r = self.client.post(reverse('events:join', args=[self.event.slug]),
                             {'division': self.div.pk, 'partner': 'Guest', 'team_name': 'late@test.example'})
        self.assertContains(r, 'not an email address')
        self.assertEqual(self.div.spots_taken, 6)

    def test_ordinary_names_are_tidied(self):
        e, _ = registration.register(make_user('late'), self.div, partner='Guest', team_name='  Dink   Dynasty ')
        self.assertEqual(e.name, 'Dink Dynasty')

    def test_an_email_saved_earlier_is_never_shown(self):
        t = self.teams[0]
        Entry.objects.filter(pk=t.pk).update(team_name='old@test.example')
        self.client.logout()
        r = self.client.get(reverse('events:standings', args=[self.event.slug]))
        self.assertNotContains(r, 'old@test.example')
        self.assertContains(r, 'T0 A')
