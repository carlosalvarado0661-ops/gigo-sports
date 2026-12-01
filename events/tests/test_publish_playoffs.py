"""The publish check reflects the matches as they are; playoffs survive ties, gaps and corrections."""
from datetime import time, timedelta
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import Division, Event, Match, Meeting
from events.services import playoffs, proposals, review, roster, scheduling, scoring
from events.services.standings import division_standings
from .factories import PASSWORD, add_players, add_teams, make_division, make_event, make_meeting, make_user
from .test_reliability import add_match


class PublishCheckTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, capacity=8)
        self.teams = add_teams(self.div, 6)
        self.week = make_meeting(self.event, 1, courts=4, matches_per_entry=2)
        self.client.login(username=self.director.username, password=PASSWORD)

    def generate(self, meeting=None):
        scheduling.generate_meeting(meeting or self.week)

    def warnings(self, meeting=None):
        return review.review(Meeting.objects.get(pk=(meeting or self.week).pk))['warnings']

    def page(self):
        return self.client.get(reverse('events:org_meeting', args=[self.event.slug, 1]))

    def press(self, confirm=''):
        self.client.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'confirm': confirm})
        self.week.refresh_from_db()
        return self.week.is_published

    def test_a_clean_week_publishes_in_one_press(self):
        self.generate()
        self.assertEqual(self.warnings(), [])
        self.assertContains(self.page(), 'Every target is met')
        self.assertTrue(self.press())

    def test_deleted_match_is_counted_at_once_and_needs_confirmation(self):
        self.generate()
        m = self.week.matches.first()
        names = m.a1.name, m.b1.name
        self.client.post(reverse('events:org_match_delete', args=[self.event.slug, m.pk]))
        page = self.page()
        self.assertContains(page, '5 of 6 matches scheduled')
        self.assertNotContains(page, '6 of 6')
        text = ' '.join(self.warnings())
        self.assertIn('5 of 6 matches scheduled', text)
        for n in names:
            self.assertIn(f'{n} (1 of 2)', text)
        self.assertFalse(self.press())
        self.assertFalse(self.press('wrong'))
        self.assertTrue(self.press(page.context['review']['digest']))

    def test_confirmation_is_only_for_the_warnings_that_were_shown(self):
        self.generate()
        self.week.matches.first().delete()
        seen = self.page().context['review']['digest']
        self.week.matches.first().delete()
        self.assertFalse(self.press(seen))

    def test_confirming_never_allows_a_double_booking(self):
        self.generate()
        a = self.week.matches.filter(slot_index=0).first()
        add_match(self.week, self.div, a.a1, a.b1, 0, a.court)
        self.assertFalse(self.press(review.review(self.week)['digest']))

    def test_a_division_with_no_matches_is_named(self):
        self.generate()
        other = make_division(self.event, capacity=4, level='advanced')
        add_teams(other, 2, prefix='q')
        scheduling.ensure_plans(self.week)
        self.assertEqual(self.warnings(), [f'{other.name}: has no matches.'])
        self.assertFalse(self.press())

    def test_an_empty_division_is_not_a_warning(self):
        self.generate()
        make_division(self.event, capacity=4, level='advanced')
        scheduling.ensure_plans(self.week)
        self.assertEqual(self.warnings(), [])

    def test_conflicting_targets_are_listed(self):
        self.generate()
        self.week.plans.update(total_matches=4)
        self.assertIn('targets need attention', ' '.join(self.warnings()))

    def test_repeated_opponents_are_listed(self):
        self.generate()
        m = self.week.matches.filter(slot_index=0).first()
        add_match(self.week, self.div, m.b1, m.a1, 5, 1)
        text = ' '.join(self.warnings())
        self.assertIn('Repeated this meeting', text)
        self.assertIn(m.a1.name, text)
        self.week.plans.update(rematch_policy='allow')
        self.assertNotIn('Repeated', ' '.join(self.warnings()))
        self.assertTrue(any('Repeated' in i for d in review.review(self.week)['divisions'] for i in d['info']))

    def test_every_opponent_twice_is_not_a_repeat(self):
        self.week.plans.update(rule='rr2', matches_per_entry=None)
        Meeting.objects.filter(pk=self.week.pk).update(end_time=time(23))
        self.week.refresh_from_db()
        self.generate()
        self.assertEqual(self.warnings(), [])

    def test_rematches_from_other_weeks_warn_only_when_they_should_be_avoided(self):
        self.generate()
        m = self.week.matches.first()
        w2 = make_meeting(self.event, 2, matches_per_entry=2)
        add_match(w2, self.div, m.a1, m.b1)
        self.assertNotIn('another week', ' '.join(self.warnings(w2)))
        w2.plans.update(rematch_policy='avoid_league')
        self.assertIn('Also in another week', ' '.join(self.warnings(w2)))

    def test_short_rest_and_outside_the_window_need_confirmation(self):
        self.week.matches.all().delete()
        Meeting.objects.filter(pk=self.week.pk).update(rest_minutes=20)
        self.week.refresh_from_db()
        add_match(self.week, self.div, self.teams[0], self.teams[1], 0, 1)
        add_match(self.week, self.div, self.teams[0], self.teams[2], 1, 1)
        add_match(self.week, self.div, self.teams[3], self.teams[4], 9, 1)
        text = ' '.join(self.warnings())
        self.assertIn('not enough rest', text)
        self.assertIn('outside the time window', text)
        self.assertFalse(self.press())

    def test_absent_team_still_in_a_match_is_listed(self):
        self.generate()
        self.week.plans.get().absent.add(self.teams[0])
        self.assertIn(f'not attending but scheduled: {self.teams[0].name}', ' '.join(self.warnings()))

    def test_requested_pairing_that_is_missing_is_listed(self):
        self.generate()
        pair = next((a, b) for a in self.teams for b in self.teams if a.pk < b.pk and not self.week.matches.filter(
            a1__in=[a, b], b1__in=[a, b]).exists())
        self.week.plans.get().requested.create(entry_a=pair[0], entry_b=pair[1])
        self.assertIn('requested but not scheduled', ' '.join(self.warnings()))

    def test_scramble_repeat_partners_are_listed(self):
        event = make_event(self.director, name='Social')
        div = make_division(event, fmt=Division.SCRAMBLE, capacity=8)
        add_players(div, 8)
        w = make_meeting(event, 1, courts=2, end=time(21))
        w.plans.update(rule='rotation', matches_per_entry=None)
        scheduling.generate_meeting(w)
        self.assertEqual(self.warnings(w), [])
        m = w.matches.first()
        x = w.matches.exclude(pk=m.pk).filter(slot_index=1).first()
        x.a1, x.a2 = m.a1, m.a2
        x.save()
        self.assertIn('partner', ' '.join(self.warnings(w)))

    def preview(self):
        data = {'m-date': self.week.date.isoformat(), 'm-start_time': '18:00', 'm-end_time': '20:00', 'm-courts': '4',
                'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '', 'then': 'generate'}
        for p in self.week.plans.all():
            data |= {f'p{p.pk}-rule': 'count', f'p{p.pk}-matches_per_entry': '3', f'p{p.pk}-total_matches': '',
                     f'p{p.pk}-target_choice': '', f'p{p.pk}-rematch_policy': 'avoid_meeting'}
        return self.client.post(reverse('events:org_meeting', args=[self.event.slug, 1]), data, follow=True)

    def test_a_division_with_one_team_does_not_block_a_preview(self):
        self.generate()
        scheduling.publish_meeting(self.week)
        other = make_division(self.event, capacity=4, level='advanced')
        add_teams(other, 1, prefix='q')
        scheduling.ensure_plans(self.week)
        page = self.preview()
        self.week.refresh_from_db()
        self.assertEqual(self.week.proposal['blocking'], [])
        self.assertContains(page, 'not enough teams to play (1 available)')
        url = reverse('events:org_meeting_proposal', args=[self.event.slug, 1])
        self.client.post(url, {'action': 'publish'})
        self.assertEqual(self.week.matches.count(), 6)
        self.client.post(url, {'action': 'publish', 'confirm': self.week.proposal['review']['digest']})
        self.assertEqual(self.week.matches.count(), 9)

    def test_live_counts_stay_live_while_a_preview_waits(self):
        self.generate()
        scheduling.publish_meeting(self.week)
        page = self.preview()
        self.assertContains(page, '6 of 6 matches scheduled')
        self.assertEqual(len(page.context['proposal']['matches']), 9)


class PlayoffTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.client.login(username=self.director.username, password=PASSWORD)

    def build(self, n=4, size=2, play=True, **kw):
        self.event = make_event(self.director, kind='tournament', name='Cup', status=Event.STATUS_LIVE)
        self.div = make_division(self.event, capacity=8, playoff_size=size)
        self.teams = add_teams(self.div, n)
        self.week = make_meeting(self.event, 1, rule='rr1', **({'courts': 4, 'start': time(8), 'end': time(12)} | kw))
        scheduling.generate_meeting(self.week)
        scheduling.publish_meeting(self.week)
        if play:
            rank = {t.pk: i for i, t in enumerate(self.teams)}
            for m in self.week.matches.all():
                a = rank[m.a1_id] < rank[m.b1_id]
                scoring.record_score(m, self.director, 11 if a else 5, 5 if a else 11)

    def url(self):
        return reverse('events:org_playoffs', args=[self.event.slug, self.div.pk])

    def post(self, **data):
        r = self.client.post(self.url(), data, follow=True)
        self.div.refresh_from_db()
        return r

    def seed(self):
        playoffs.publish_seeds(self.div, [e.pk for e in playoffs.seeding_state(self.div)['proposed']])
        self.div.refresh_from_db()

    def bracket(self):
        return self.div.matches.filter(stage=Match.PLAYOFF).order_by('playoff_round', 'bracket_position')

    def beat(self, winner, loser):
        for m in self.week.matches.all():
            if set(m.entry_ids()) == {winner.pk, loser.pk}:
                a = m.a1_id == winner.pk
                scoring.record_score(m, self.director, 11 if a else 0, 0 if a else 11)

    def all_tied(self, size=2):
        """Three teams beat each other in a circle with equal scores."""
        self.build(3, size, play=False)
        x, y, z = (t.pk for t in self.teams)
        for m in self.week.matches.all():
            a = (m.a1_id, m.b1_id) in {(x, y), (y, z), (z, x)}
            scoring.record_score(m, self.director, 11 if a else 5, 5 if a else 11)

    def test_withdrawn_team_in_a_tie_does_not_crash_the_page(self):
        self.all_tied(0)
        roster.withdraw(self.teams[0], self.director)
        for size in (0, 2):
            Division.objects.filter(pk=self.div.pk).update(playoff_size=size)
            self.assertEqual(self.client.get(self.url()).status_code, 200)

    def test_tie_with_a_withdrawn_team_can_be_settled(self):
        self.all_tied(0)
        roster.withdraw(self.teams[0], self.director)
        rest = [t.pk for t in self.teams[1:]]
        self.assertEqual(sorted(playoffs.seeding_state(self.div)['top_tie_ids']), sorted(rest))
        self.post(action='resolve', order=f'{rest[1]},{rest[0]}')
        state = playoffs.seeding_state(self.div)
        self.assertEqual(state['top_tie'], [])
        self.assertEqual(state['rows'][0].participant, rest[1])
        self.post(action='finish')
        self.assertEqual(self.div.champion_id, rest[1])

    def test_last_active_team_of_a_tie_needs_no_decision(self):
        self.all_tied(0)
        for t in self.teams[:2]:
            roster.withdraw(t, self.director)
        state = playoffs.seeding_state(self.div)
        self.assertEqual((state['top_tie'], [r.unresolved for r in state['rows']]), ([], [False]))

    def test_incomplete_or_invented_tie_orders_are_refused(self):
        self.all_tied(2)
        a, b, c = (t.pk for t in self.teams)
        for order in ([a, b], [a, a, b], [a, b, 99999], [a, b, c, 99999]):
            self.post(action='resolve', order=','.join(map(str, order)))
            self.assertEqual(self.div.tie_overrides, [])
        self.post(action='resolve', order=f'{c},{a},{b}')
        self.assertEqual(division_standings(self.div)[0].participant, c)

    def test_no_seeding_or_finishing_before_any_result(self):
        self.event = make_event(self.director, kind='tournament')
        self.div = make_division(self.event, capacity=4, playoff_size=4)
        teams = add_teams(self.div, 4)
        self.post(action='publish', seed=[t.pk for t in teams])
        self.assertFalse(self.div.seeds_published)
        self.assertContains(self.client.get(self.url()), 'No results yet')
        Division.objects.filter(pk=self.div.pk).update(playoff_size=0)
        self.post(action='finish')
        self.assertFalse(self.div.finished)

    def test_a_lone_team_cannot_be_declared_winner_without_playing(self):
        self.event = make_event(self.director, kind='tournament')
        self.div = make_division(self.event, capacity=4, playoff_size=0)
        add_teams(self.div, 1)
        self.post(action='finish')
        self.assertFalse(self.div.finished)

    def test_a_qualifier_without_a_result_blocks_seeding(self):
        self.build(3, 4)
        add_teams(self.div, 1, prefix='late')
        with self.assertRaisesMessage(playoffs.PlayoffError, 'at least one result'):
            self.seed()

    # ---- late corrections

    def test_correction_that_changes_the_seeds_is_flagged_and_can_be_reseeded(self):
        self.build()
        self.seed()
        self.assertEqual(playoffs.stale_reason(self.div), '')
        m = next(m for m in self.week.matches.all() if set(m.entry_ids()) == {self.teams[0].pk, self.teams[1].pk})
        a = m.a1_id == self.teams[1].pk
        r = self.client.post(reverse('events:match_score', args=[m.pk]),
                             {'score_a': 11 if a else 0, 'score_b': 0 if a else 11}, follow=True)
        self.assertContains(r, 'standings have changed')
        self.assertContains(self.client.get(self.url()), 'standings have changed')
        self.assertEqual(self.bracket().get().a1, self.teams[0])          # nothing changes by itself
        self.post(action='reset_bracket')
        self.assertFalse(self.div.seeds_published or self.bracket().exists())
        self.seed()
        self.assertEqual(self.bracket().get().a1, self.teams[1])
        self.assertEqual(playoffs.stale_reason(self.div), '')

    def test_correction_that_changes_nothing_is_not_flagged(self):
        self.build()
        self.seed()
        self.beat(self.teams[0], self.teams[3])
        self.assertEqual(playoffs.stale_reason(self.div), '')

    def test_directors_own_seed_order_is_not_flagged(self):
        self.build()
        playoffs.publish_seeds(self.div, [self.teams[1].pk, self.teams[0].pk])
        self.div.refresh_from_db()
        self.assertEqual(playoffs.stale_reason(self.div), '')

    def test_withdrawal_after_seeding_is_not_a_changed_result(self):
        self.build(4, 4)
        self.seed()
        roster.withdraw(self.teams[1], self.director)
        self.assertEqual(playoffs.stale_reason(Division.objects.get(pk=self.div.pk)), '')

    def test_cleared_result_after_seeding_is_flagged(self):
        self.build()
        self.seed()
        scoring.clear_result(self.week.matches.filter(stage=Match.POOL).first(), self.director)
        self.assertIn('cleared or added', playoffs.stale_reason(self.div))

    def test_a_played_bracket_cannot_be_removed(self):
        self.build(4, 4)
        self.seed()
        scoring.record_score(self.bracket().first(), self.director, 11, 4)
        r = self.post(action='reset_bracket')
        self.assertContains(r, 'Clear it first')
        self.assertTrue(self.div.seeds_published)
        self.assertEqual(self.bracket().count(), 3)
        self.assertNotContains(r, 'value="reset_bracket"')

    def test_changed_leaderboard_winner_is_flagged_and_can_be_redone(self):
        self.build(4, 0)
        self.post(action='finish')
        self.assertEqual(self.div.champion, self.teams[0])
        self.assertEqual(playoffs.stale_reason(self.div), '')
        for t in self.teams[1:]:
            self.beat(t, self.teams[0])
        self.assertContains(self.client.get(self.url()), 'since the winner was declared')
        self.div.refresh_from_db()
        self.assertEqual(self.div.champion, self.teams[0])
        self.post(action='reopen')
        self.assertFalse(self.div.finished)
        self.post(action='finish')
        self.assertEqual(self.div.champion, self.teams[1])

    def test_only_managers_can_reset_or_reopen(self):
        self.build()
        self.seed()
        self.client.login(username=make_user('stranger').username, password=PASSWORD)
        self.assertEqual(self.client.post(self.url(), {'action': 'reset_bracket'}).status_code, 404)
        self.assertTrue(self.bracket().exists())

    # ---- window

    def test_bracket_that_would_run_past_the_window_is_refused_whole(self):
        self.build(4, 4, start=time(9), end=time(10), slot=20, courts=2)      # three rounds fill the hour
        with self.assertRaisesMessage(playoffs.PlayoffError, 'ends at 10:00 AM'):
            self.seed()
        self.div.refresh_from_db()
        self.assertFalse(self.div.seeds_published or self.bracket().exists())
        Meeting.objects.filter(pk=self.week.pk).update(end_time=time(10, 40))
        self.seed()
        self.assertEqual([m.slot_index for m in self.bracket()], [3, 3, 4])
        self.assertEqual([c for c in scheduling.meeting_conflicts(Meeting.objects.get(pk=self.week.pk))], [])

    def test_rounds_never_share_a_slot_and_keep_the_rest_time(self):
        self.build(4, 4, rest=20, slot=20, courts=2, start=time(8), end=time(14))
        self.seed()
        last_pool = max(m.slot_index for m in self.week.matches.filter(stage=Match.POOL))
        semi1, semi2, final = [m.slot_index for m in self.bracket()]
        self.assertGreaterEqual(min(semi1, semi2), last_pool + 2)
        self.assertGreaterEqual(final, max(semi1, semi2) + 2)

    def test_one_court_plays_semifinals_one_after_another(self):
        self.build(4, 4, courts=1, slot=20, start=time(8), end=time(13))
        self.seed()
        slots = [m.slot_index for m in self.bracket()]
        self.assertEqual(slots, sorted(set(slots)))

    def test_bracket_uses_free_courts_beside_another_division(self):
        self.build(2, 2, start=time(8), end=time(9), slot=20, courts=2)
        other = make_division(self.event, capacity=4, level='advanced')
        x, y = add_teams(other, 2, prefix='o')
        for slot in (1, 2):
            add_match(self.week, other, x, y, slot, 1)
        self.seed()
        final = self.bracket().get()
        self.assertEqual((final.slot_index, final.court), (1, 2))

    def test_bracket_goes_to_the_latest_session_by_date(self):
        self.build()
        later = make_meeting(self.event, 2, day=self.week.date + timedelta(days=5))
        make_meeting(self.event, 3, day=self.week.date - timedelta(days=1))
        self.seed()
        self.assertEqual(self.bracket().get().meeting, later)

    def test_todays_bracket_is_not_placed_in_the_past(self):
        self.build(2, 2, start=time(8), end=time(12), slot=20, day=timezone.localdate())
        late = timezone.localtime().replace(hour=10, minute=5)
        with mock.patch('events.services.playoffs.timezone.localtime', return_value=late):
            self.seed()
        self.assertEqual(self.bracket().get().start_time, time(10, 20))

    def test_proposals_still_work_around_a_bracket(self):
        self.build()
        self.seed()
        p = proposals.propose(self.week)
        self.assertEqual(p['blocking'], [])
