"""Published weeks change safely, nobody is double-booked, and pages know today's date."""
from datetime import time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import Division, Entry, Event, Match, Meeting
from events.services import partners, players, playoffs, proposals, registration, roster, scheduling, scoring
from events.services.dates import focus_meeting
from .factories import PASSWORD, add_role, add_teams, make_division, make_event, make_meeting, make_user


def day(n):
    return timezone.localdate() + timedelta(days=n)


def snapshot(meeting):
    return sorted(meeting.matches.values_list('pk', 'slot_index', 'court', 'start_time', 'a1', 'b1', 'status'))


def add_match(meeting, division, a, b, slot=0, court=1):
    m = Match.objects.create(event=meeting.event, division=division, meeting=meeting, a1=a, b1=b, slot_index=slot,
                             court=court, start_time=meeting.slot_time(slot))
    from events.services.lineups import snapshot_lineup
    snapshot_lineup(m)
    return m


class Base(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, capacity=8)
        self.teams = add_teams(self.div, 6)
        self.week = make_meeting(self.event, 1, courts=4, matches_per_entry=2)
        self.client.login(username=self.director.username, password=PASSWORD)

    def publish(self):
        scheduling.generate_meeting(self.week)
        scheduling.publish_meeting(self.week)
        self.week.refresh_from_db()
        return snapshot(self.week)

    def post(self, then='', follow=True, meeting=None, plan=None, **over):
        m = meeting or self.week
        data = {'m-date': m.date.isoformat(), 'm-start_time': '18:00', 'm-end_time': '20:00', 'm-courts': '4',
                'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '', 'then': then}
        for p in m.plans.all():
            data |= {f'p{p.pk}-rule': 'count', f'p{p.pk}-matches_per_entry': '2', f'p{p.pk}-total_matches': '',
                     f'p{p.pk}-target_choice': '', f'p{p.pk}-rematch_policy': 'avoid_meeting'}
            data |= {f'p{p.pk}-{k}': v for k, v in (plan or {}).items()}
        data |= {f'm-{k}': v for k, v in over.items()}
        return self.client.post(reverse('events:org_meeting', args=[self.event.slug, m.number]), data, follow=follow)

    def decide(self, action):
        return self.client.post(reverse('events:org_meeting_proposal', args=[self.event.slug, 1]),
                                {'action': action}, follow=True)


class PublishedWeekTests(Base):
    def test_preview_leaves_the_live_schedule_alone(self):
        live = self.publish()
        r = self.post('generate', plan={'matches_per_entry': '3'}, start_time='18:30')
        self.assertEqual(snapshot(self.week), live)
        self.week.refresh_from_db()
        self.assertEqual(self.week.start_time, time(18))
        self.assertEqual(self.week.plans.get().matches_per_entry, 2)
        self.assertEqual(len(self.week.proposal['matches']), 9)
        self.assertContains(r, 'Proposed changes')
        self.assertContains(r, 'Publish these changes')
        self.assertContains(r, 'value="18:30')          # the forms show what was proposed

    def test_publishing_a_preview_replaces_only_unplayed_matches(self):
        self.publish()
        done = self.week.matches.order_by('slot_index', 'court').first()
        scoring.record_score(done, self.director, 11, 4)
        self.post('generate', plan={'matches_per_entry': '3'}, courts='2', end_time='21:00')
        self.decide('publish')
        self.week.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual((done.score_a, done.score_b), (11, 4))
        self.assertEqual(self.week.matches.count(), 9)
        self.assertEqual((self.week.status, self.week.courts, self.week.proposal), (Meeting.PUBLISHED, 2, None))
        self.assertFalse([c for c in scheduling.meeting_conflicts(self.week) if c['hard'] and done.pk not in c['match_ids']])
        for m in self.week.matches.all():
            self.assertTrue(m.lineup.exists())

    def test_a_new_date_says_where_each_match_moved_from(self):
        self.publish()
        before = {m.pk: scheduling.fmt_time(m.start_time) for m in self.week.matches.all()}
        old = self.week.date
        self.post('generate', date=day(5).isoformat(), start_time='19:00', end_time='21:00')
        self.decide('publish')
        kept = [m for m in self.week.matches.all() if m.pk in before]
        self.assertTrue(kept)
        for m in kept:
            self.assertTrue(m.was_rescheduled)
            self.assertIn(f'{old:%b} {old.day} {before[m.pk]}', m.reschedule_note)
        for m in self.week.matches.all():
            if m.pk not in before:
                self.assertFalse(m.was_rescheduled)

    def test_discard_keeps_the_live_schedule(self):
        live = self.publish()
        self.post('generate', plan={'matches_per_entry': '3'})
        self.decide('discard')
        self.week.refresh_from_db()
        self.assertIsNone(self.week.proposal)
        self.assertEqual(snapshot(self.week), live)

    def test_conflicting_targets_never_wipe_players_matches(self):
        live = self.publish()
        r = self.post('generate', plan={'matches_per_entry': '2', 'total_matches': '4'})
        self.assertEqual(snapshot(self.week), live)
        self.assertContains(r, 'Must fix')
        self.assertContains(self.decide('publish'), 'Fix the problems')
        self.assertEqual(snapshot(self.week), live)

    def test_draft_with_conflicting_targets_keeps_its_matches(self):
        scheduling.generate_meeting(self.week)
        before = snapshot(self.week)
        self.week.plans.update(total_matches=4)
        report = scheduling.generate_meeting(Meeting.objects.get(pk=self.week.pk))
        self.assertTrue(report['blocked'])
        self.assertEqual(snapshot(self.week), before)

    def test_a_schedule_that_does_not_fit_cannot_replace_the_live_one(self):
        live = self.publish()
        self.post('generate', courts='1', end_time='18:40')
        self.decide('publish')
        self.assertEqual(snapshot(self.week), live)

    def test_result_recorded_after_preview_makes_it_out_of_date(self):
        self.publish()
        self.post('generate', plan={'matches_per_entry': '3'})
        scoring.record_score(self.week.matches.first(), self.director, 11, 2)
        live = snapshot(self.week)
        r = self.decide('publish')
        self.assertContains(r, 'changed since this was prepared')
        self.assertEqual(snapshot(self.week), live)

    def test_new_clash_elsewhere_after_preview_is_refused(self):
        self.publish()
        self.post('generate', start_time='18:00', end_time='20:00', plan={'matches_per_entry': '3'})
        other = make_meeting(self.event, 2, day=self.week.date)
        add_match(other, self.div, self.teams[0], self.teams[1], slot=0, court=1)
        live = snapshot(self.week)
        with self.assertRaises(proposals.ProposalError):
            proposals.publish(self.week)
        self.assertEqual(snapshot(self.week), live)

    def test_saving_a_new_start_time_updates_match_times(self):
        self.publish()
        self.post('save', start_time='18:30', end_time='20:30')
        self.week.refresh_from_db()
        for m in self.week.matches.all():
            self.assertEqual(m.start_time, self.week.slot_time(m.slot_index))
            self.assertIn('Moved from', m.reschedule_note)

    def test_saving_draft_times_is_not_a_reschedule(self):
        scheduling.generate_meeting(self.week)
        self.post('save', start_time='18:30', end_time='20:30')
        self.week.refresh_from_db()
        for m in self.week.matches.all():
            self.assertEqual(m.start_time, self.week.slot_time(m.slot_index))
            self.assertFalse(m.was_rescheduled)

    def test_played_match_keeps_the_time_it_was_played(self):
        self.publish()
        m = self.week.matches.filter(slot_index=0).first()
        scoring.record_score(m, self.director, 11, 3)
        self.post('save', start_time='18:30', end_time='20:30')
        m.refresh_from_db()
        self.assertEqual(m.start_time, time(18))

    def test_settings_the_live_schedule_cannot_keep_are_refused(self):
        live = self.publish()
        r = self.post('save', courts='1')
        self.assertContains(r, 'Not saved')
        self.assertContains(r, 'value="1"')             # what was typed is still there
        self.week.refresh_from_db()
        self.assertEqual(self.week.courts, 4)
        self.assertEqual(snapshot(self.week), live)

    def test_players_do_not_see_a_preview(self):
        self.publish()
        self.post('generate', plan={'matches_per_entry': '3'}, start_time='19:20', end_time='21:40')
        self.client.logout()
        r = self.client.get(reverse('events:schedule', args=[self.event.slug]))
        self.assertNotContains(r, '9:20 PM')
        self.assertNotContains(r, 'Proposed')

    def test_only_managers_can_publish_a_preview(self):
        self.publish()
        self.post('generate', plan={'matches_per_entry': '3'})
        live = snapshot(self.week)
        for key in ('scorer', 'stranger'):
            u = make_user(key)
            if key == 'scorer':
                add_role(self.event, u)
            self.client.login(username=u.username, password=PASSWORD)
            self.assertIn(self.decide('publish').status_code, (403, 404))
        self.assertEqual(snapshot(self.week), live)

    def test_unpublish_forgets_the_preview(self):
        self.publish()
        self.post('generate', plan={'matches_per_entry': '3'})
        self.client.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'action': 'unpublish'})
        self.week.refresh_from_db()
        self.assertIsNone(self.week.proposal)


class OverlapTests(Base):
    def test_two_meetings_on_one_day_never_share_a_player_or_court(self):
        self.publish()
        other = make_meeting(self.event, 2, day=self.week.date, start=time(18), end=time(22), courts=4, matches_per_entry=2)
        scheduling.generate_meeting(other)
        self.assertEqual([c for c in scheduling.meeting_conflicts(other) if c['hard']], [])
        scheduling.publish_meeting(other)

    def test_same_day_clash_blocks_publishing_both_ways(self):
        self.publish()
        other = make_meeting(self.event, 2, day=self.week.date)
        played = self.week.matches.filter(slot_index=0).first()
        add_match(other, self.div, played.a1, next(t for t in self.teams if t.pk not in played.entry_ids()), 0, 4)
        kinds = {c['kind'] for c in scheduling.meeting_conflicts(other) if c['hard']}
        self.assertIn('overlap', kinds)
        self.assertTrue([c for c in scheduling.meeting_conflicts(self.week) if c['hard']])
        with self.assertRaises(ValueError):
            scheduling.publish_meeting(other)

    def test_partial_time_overlap_counts(self):
        a = make_meeting(self.event, 2, day=day(9), start=time(18), slot=20)
        b = make_meeting(self.event, 3, day=day(9), start=time(18, 10), slot=20)
        add_match(a, self.div, self.teams[0], self.teams[1], 0, 1)
        add_match(b, self.div, self.teams[2], self.teams[3], 0, 1)
        self.assertEqual([c['kind'] for c in scheduling.meeting_conflicts(b) if c['hard']], ['court'])
        b.start_time = time(18, 20)
        b.save()
        self.assertEqual(scheduling.meeting_conflicts(b), [])

    def edit(self, match, **over):
        data = {'slot_index': match.slot_index, 'court': match.court, 'a1': match.a1_id, 'b1': match.b1_id,
                'reschedule_note': ''} | over
        return self.client.post(reverse('events:org_match_edit', args=[self.event.slug, match.pk]), data, follow=True)

    def test_manual_edit_cannot_double_book_a_published_week(self):
        live = self.publish()
        a = self.week.matches.filter(slot_index=0).first()
        b = self.week.matches.exclude(slot_index=0).first()
        r = self.edit(b, slot_index=0, court=a.court)
        self.assertContains(r, 'Not saved')
        self.assertEqual(snapshot(self.week), live)

    def test_manual_edit_of_a_draft_saves_with_a_warning(self):
        scheduling.generate_meeting(self.week)
        a = self.week.matches.filter(slot_index=0).first()
        b = self.week.matches.exclude(slot_index=0).first()
        r = self.edit(b, slot_index=0, court=a.court)
        self.assertContains(r, 'creates a conflict')

    def test_added_match_cannot_double_book_a_published_week(self):
        self.publish()
        a = self.week.matches.filter(slot_index=0).first()
        before = self.week.matches.count()
        r = self.client.post(reverse('events:org_match_add', args=[self.event.slug, 1]), {
            'division': self.div.pk, 'slot_index': 0, 'court': a.court, 'a1': a.a1_id, 'b1': a.b1_id,
            'reschedule_note': ''}, follow=True)
        self.assertContains(r, 'Not added')
        self.assertEqual(self.week.matches.count(), before)

    def second_division_match(self):
        """A match in another division that overlaps a match of self.teams[0]."""
        self.publish()
        mine = next(m for m in self.week.matches.all() if self.teams[0].pk in m.entry_ids())
        other = make_division(self.event, capacity=4, level='advanced')
        x, y = add_teams(other, 2, prefix='q')
        scheduling.ensure_plans(self.week)
        busy = set(self.week.matches.filter(slot_index=mine.slot_index).values_list('court', flat=True))
        court = next(c for c in range(1, 5) if c not in busy)
        return other, x, y, add_match(self.week, other, x, y, mine.slot_index, court)

    def test_substitute_who_already_plays_then_is_refused(self):
        _, x, _, _ = self.second_division_match()
        busy = self.teams[0].player1
        preview = roster.substitute_preview(x, 'player2', busy.email)
        self.assertTrue(any(c['hard'] for c in preview['clashes']))
        with self.assertRaises(roster.RosterError):
            roster.substitute(x, 'player2', busy.email, self.director)
        x.refresh_from_db()
        self.assertNotEqual(x.player2_id, busy.pk)
        url = reverse('events:org_substitute', args=[self.event.slug, x.pk])
        r = self.client.post(url, {'slot': 'player2', 'substitute': busy.email})
        self.assertContains(r, 'Double booking')
        self.assertNotContains(r, 'Apply substitution')

    def test_partner_cannot_accept_into_a_clash(self):
        _, x, _, _ = self.second_division_match()
        busy = self.teams[0].player1
        Entry.objects.filter(pk=x.pk).update(player2=busy, partner_status=Entry.PENDING)
        with self.assertRaises(partners.PartnerError):
            partners.respond(busy, x.pk, True)
        self.assertEqual(partners.respond(busy, x.pk, False).partner_status, Entry.NEEDED)
        with self.assertRaises(partners.PartnerError):
            partners.change_partner(x.player1, x.pk, busy.email)

    def test_guests_with_one_name_only_warn(self):
        self.teams[0].player2, self.teams[0].player2_name = None, 'Sam Lee'
        self.teams[2].player2, self.teams[2].player2_name = None, 'sam  lee'
        self.teams[0].save()
        self.teams[2].save()
        add_match(self.week, self.div, self.teams[0], self.teams[1], 0, 1)
        add_match(self.week, self.div, self.teams[2], self.teams[3], 0, 2)
        found = scheduling.meeting_conflicts(self.week)
        self.assertEqual([(c['kind'], c['hard']) for c in found], [('guest', False)])
        scheduling.publish_meeting(self.week)

    def other_organizer(self, same_director=False, name='Secret Club Night', venue='Elsewhere'):
        owner = self.director if same_director else make_user('rival', organizer=True)
        event = make_event(owner, name=name, venue=venue, visibility=Event.VIS_PUBLIC if same_director else 'unlisted')
        div = make_division(event, capacity=4)
        x, _ = registration.register(self.teams[0].player1, div, partner='Guest One', by_staff=True)
        y = add_teams(div, 1, prefix='z')[0]
        meeting = make_meeting(event, 1, day=self.week.date, courts=4)
        return meeting, div, x, y

    def test_another_organizers_schedule_warns_without_naming_it(self):
        self.publish()
        mine = next(m for m in self.week.matches.all() if self.teams[0].pk in m.entry_ids())
        meeting, div, x, y = self.other_organizer()
        add_match(meeting, div, x, y, mine.slot_index, 1)
        self.assertFalse([c for c in scheduling.meeting_conflicts(self.week) if c['kind'] == 'other_event'])   # still a draft
        scheduling.publish_meeting(meeting)
        found = [c for c in scheduling.meeting_conflicts(self.week) if c['kind'] == 'other_event']
        self.assertEqual([c['hard'] for c in found], [False])
        page = self.client.get(reverse('events:org_meeting', args=[self.event.slug, 1]))
        self.assertContains(page, 'another event')
        for hidden in ('Secret Club Night', 'Elsewhere', 'Z0'):
            self.assertNotContains(page, hidden)

    def test_another_organizer_never_blocks_this_schedule(self):
        meeting, div, x, y = self.other_organizer()
        for s in range(meeting.slot_count):
            add_match(meeting, div, x, y, s, 1)
        Meeting.objects.filter(pk=meeting.pk).update(status=Meeting.PUBLISHED)
        report = scheduling.generate_meeting(self.week)
        self.assertEqual(report['problems'], [])
        scheduling.publish_meeting(self.week)

    def test_generator_avoids_other_events_when_it_can(self):
        meeting, div, x, y = self.other_organizer()
        add_match(meeting, div, x, y, 0, 1)
        Meeting.objects.filter(pk=meeting.pk).update(status=Meeting.PUBLISHED)
        scheduling.generate_meeting(self.week)
        self.assertFalse([c for c in scheduling.meeting_conflicts(self.week) if c['kind'] == 'other_event'])

    def test_one_director_two_events_one_court_warns_by_name(self):
        self.publish()
        meeting, div, x, y = self.other_organizer(same_director=True, name='My Other Night', venue=self.event.venue)
        used = self.week.matches.first()
        add_match(meeting, div, x, y, used.slot_index, used.court)
        Meeting.objects.filter(pk=meeting.pk).update(status=Meeting.PUBLISHED)
        found = [c for c in scheduling.meeting_conflicts(self.week) if 'court' in c['detail']]
        self.assertTrue(found and all(not c['hard'] and 'My Other Night' in c['detail'] for c in found))

    def test_bracket_is_placed_around_another_meeting(self):
        event = make_event(self.director, name='Cup')
        div = make_division(event, capacity=4, playoff_size=2)
        a, b = add_teams(div, 2, prefix='c')
        side = make_division(event, capacity=4, level='advanced')
        c, d = add_teams(side, 2, prefix='d')
        other = make_meeting(event, 1, courts=1, day=day(3))
        add_match(other, side, c, d, 1, 1)
        meeting = make_meeting(event, 2, courts=1, day=day(3))
        m = add_match(meeting, div, a, b, 0, 1)
        scheduling.publish_meeting(meeting)
        scoring.record_score(m, self.director, 11, 5)
        playoffs.publish_seeds(div, [a.pk, b.pk])
        final = div.matches.get(stage=Match.PLAYOFF)
        self.assertEqual((final.meeting, final.slot_index), (meeting, 2))
        self.assertFalse([x for x in scheduling.meeting_conflicts(final.meeting) if x['kind'] in ('court', 'overlap')])


class TodayTests(Base):
    def info(self):
        return players.next_match_info(self.teams[0].player1, self.event)

    def meeting(self, number, offset, entries=(0, 1), **kw):
        m = make_meeting(self.event, number, day=day(offset), **kw)
        add_match(m, self.div, self.teams[entries[0]], self.teams[entries[1]], 0, 1)
        Meeting.objects.filter(pk=m.pk).update(status=Meeting.PUBLISHED)
        m.refresh_from_db()
        return m

    def test_next_match_is_never_in_the_past(self):
        self.meeting(2, -3)
        soon = self.meeting(3, 4)
        info = self.info()
        self.assertEqual(info['match'].meeting, soon)
        self.assertEqual(info['overdue'], 1)
        self.client.login(username=self.teams[0].player1.username, password=PASSWORD)
        self.assertContains(self.client.get(reverse('events:me', args=[self.event.slug])), 'no result')

    def test_a_match_today_is_next(self):
        today_match = self.meeting(2, 0)
        self.assertEqual(self.info()['match'].meeting, today_match)

    def test_bye_names_the_week_and_the_next_match_still_shows(self):
        self.meeting(2, 2, entries=(2, 3))
        later = self.meeting(3, 9)
        info = self.info()
        self.assertEqual(info['match'].meeting, later)
        self.assertEqual([b.number for b in info['byes']], [2])

    def test_past_published_week_is_not_a_bye(self):
        self.week.delete()
        self.meeting(2, -2, entries=(2, 3))
        info = self.info()
        self.assertEqual(info['byes'], [])
        self.assertNotIn('bye', info['message'])

    def test_finished_event_says_so(self):
        Meeting.objects.all().delete()
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-20), end_date=day(-2))
        self.event.refresh_from_db()
        self.assertEqual(self.info()['message'], 'This event has finished.')

    def test_player_with_nothing_left_is_not_told_bye(self):
        Meeting.objects.all().delete()
        m = self.meeting(2, 0)
        scoring.record_score(m.matches.get(), self.director, 11, 2)
        self.assertEqual(self.info()['message'], 'You have no more matches scheduled.')

    def test_focus_is_today_then_next_then_last(self):
        past, now, later = self.meeting(2, -1), self.meeting(3, 0), self.meeting(4, 6)
        self.assertEqual(focus_meeting([past, now, later]), now)
        self.assertEqual(focus_meeting([past, later]), later)
        self.assertEqual(focus_meeting([past]), past)
        self.assertIsNone(focus_meeting([]))

    def test_live_now_shows_a_round_only_today(self):
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_LIVE)
        self.week.delete()
        later = self.meeting(2, 6)
        r = self.client.get(reverse('events:sport_home', args=[self.event.sport.slug]))
        item = next(x for x in r.context['live'] if x['event'] == self.event)
        self.assertEqual((item['meeting'], item['matches'], item['upcoming']), (later, [], True))
        self.assertContains(r, 'Next: Week 2')
        now = self.meeting(3, 0)
        r = self.client.get(reverse('events:sport_home', args=[self.event.sport.slug]))
        item = next(x for x in r.context['live'] if x['event'] == self.event)
        self.assertEqual((item['meeting'], len(item['matches'])), (now, 1))

    def test_an_abandoned_live_event_leaves_live_now_after_a_day(self):
        Meeting.objects.all().delete()
        for ago, shown in ((1, True), (2, False)):
            Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_LIVE, start_date=day(-ago))
            r = self.client.get(reverse('events:sport_home', args=[self.event.sport.slug]))
            self.assertEqual(any(x['event'] == self.event for x in r.context['live']), shown)

    def test_court_view_opens_todays_meeting(self):
        self.meeting(2, -7)
        now = self.meeting(3, 0)
        self.meeting(4, 7)
        r = self.client.get(reverse('events:org_courts', args=[self.event.slug]))
        self.assertEqual(r.context['meeting'], now)
        self.assertEqual(r.context['current'], 0)

    def test_schedule_opens_the_nearest_meeting(self):
        self.meeting(2, -7)
        later = self.meeting(3, 3)
        r = self.client.get(reverse('events:schedule', args=[self.event.slug]))
        self.assertEqual(r.context['meeting'], later)

    def test_registration_closes_after_the_last_day(self):
        Meeting.objects.all().delete()
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-1))
        e = Event.objects.get(pk=self.event.pk)
        self.assertFalse(e.is_registration_open)
        u = make_user('late')
        with self.assertRaises(registration.RegistrationError):
            registration.register(u, Division.objects.get(pk=self.div.pk), partner='Guest')
        self.assertFalse(players.open_for_registration(e.sport))
        self.client.logout()
        r = self.client.get(reverse('events:invite', args=[e.join_code]), follow=True)
        self.assertContains(r, 'Registration is closed')

    def test_registration_stays_open_on_the_last_day(self):
        Meeting.objects.all().delete()
        for field in ({'start_date': day(0), 'end_date': None}, {'start_date': day(-9), 'end_date': day(0)}):
            Event.objects.filter(pk=self.event.pk).update(**field)
            self.assertTrue(Event.objects.get(pk=self.event.pk).is_registration_open)

    def test_a_later_meeting_keeps_the_event_current(self):
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-9), end_date=day(-5))
        self.assertTrue(Event.objects.get(pk=self.event.pk).is_registration_open)      # week 1 is tomorrow
