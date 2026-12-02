"""Swapping two matches, editing from the court view, and every upcoming match under My events."""
from datetime import time

from django.test import TestCase
from django.urls import reverse

from events.models import Alert, Match, Meeting, ScoreAudit
from events.services import match_changes, scheduling, scoring
from .factories import PASSWORD, add_role, add_teams, make_division, make_event, make_meeting, make_user
from .test_reliability import add_match, day


class Base(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, name='Cup', kind='tournament', start_date=day(3))
        self.div = make_division(self.event, capacity=12)
        self.teams = add_teams(self.div, 6)
        self.week = make_meeting(self.event, 1, courts=3, day=day(3), end=time(22), matches_per_entry=2)
        scheduling.generate_meeting(self.week)
        self.client.login(username=self.director.username, password=PASSWORD)

    def publish(self):
        scheduling.publish_meeting(self.week)
        self.week.refresh_from_db()

    def swap(self, a, b, **extra):
        return self.client.post(reverse('events:org_match_swap', args=[self.event.slug, a.pk]), {'other': b.pk if b else ''} | extra,
                                follow=True)

    def place(self, m):
        m = Match.objects.get(pk=m.pk)
        return m.slot_index, m.court, m.start_time

    def msgs(self, r):
        return ' '.join(str(x) for x in r.context['messages'])


class SwapTests(Base):
    def pair(self, same_slot=False):
        ms = list(self.week.matches.order_by('slot_index', 'court'))
        a = ms[0]
        b = next(m for m in ms[1:] if (m.slot_index == a.slot_index) == same_slot
                 and not (same_slot is False and set(m.entry_ids()) & set(a.entry_ids())))
        return a, b

    def test_two_courts_at_the_same_time_trade_in_one_step(self):
        self.publish()
        a, b = self.pair(same_slot=True)
        pa, pb = self.place(a), self.place(b)
        r = self.swap(a, b)
        self.assertIn('Swapped', self.msgs(r))
        self.assertEqual((self.place(a), self.place(b)), (pb, pa))
        a.refresh_from_db()
        self.assertTrue(a.was_rescheduled and f'court {pa[1]}' in a.reschedule_note)
        self.assertEqual(ScoreAudit.objects.filter(action='swapped').count(), 2)

    def test_two_times_trade_and_both_sides_are_told(self):
        self.week.matches.all().delete()
        a = add_match(self.week, self.div, self.teams[0], self.teams[1], 0, 1)
        b = add_match(self.week, self.div, self.teams[2], self.teams[3], 2, 3)
        self.publish()
        pa, pb = self.place(a), self.place(b)
        self.swap(a, b)
        self.assertEqual((self.place(a), self.place(b)), (pb, pa))
        self.assertEqual(Alert.objects.filter(kind='moved').count(), 8)
        self.assertFalse(Alert.objects.filter(user=self.director).exists())

    def clash(self, a, b):
        """Would a's teams meet b's other matches at b's time, or the reverse?"""
        others = self.week.matches.exclude(pk__in=[a.pk, b.pk])
        return any(set(o.entry_ids()) & set(a.entry_ids()) for o in others.filter(slot_index=b.slot_index)) or \
            any(set(o.entry_ids()) & set(b.entry_ids()) for o in others.filter(slot_index=a.slot_index))

    def test_a_swap_that_would_double_book_is_refused_whole(self):
        self.publish()
        ms = list(self.week.matches.all())
        a, b = next((x, y) for x in ms for y in ms if x.slot_index != y.slot_index and self.clash(x, y))
        before = (self.place(a), self.place(b))
        r = self.swap(a, b)
        self.assertIn('Not swapped', self.msgs(r))
        self.assertEqual((self.place(a), self.place(b)), before)
        self.assertEqual(Alert.objects.count(), 0)

    def test_draft_swap_is_not_a_reschedule(self):
        a, b = self.pair(same_slot=True)
        self.swap(a, b)
        a.refresh_from_db()
        self.assertFalse(a.was_rescheduled)

    def test_played_cancelled_other_week_or_unplaced_cannot_be_swapped(self):
        a, b = self.pair(same_slot=True)
        scoring.record_score(b, self.director, 11, 3)
        before = self.place(a)
        self.assertIn('Choose another unplayed match', self.msgs(self.swap(a, b)))
        other_week = make_meeting(self.event, 2, day=day(4))
        x = add_match(other_week, self.div, self.teams[0], self.teams[1])
        self.assertIn('Choose another', self.msgs(self.swap(a, x)))
        self.assertIn('Choose another', self.msgs(self.swap(a, None)))
        self.assertEqual(self.place(a), before)
        c = self.week.matches.exclude(pk__in=[a.pk, b.pk]).first()
        match_changes.cancel(c, self.director)
        self.assertIn('cancelled', self.msgs(self.swap(c, a)))
        self.assertIn('has a result', self.msgs(self.swap(b, a)))

    def test_choices_on_the_edit_page(self):
        a, b = self.pair(same_slot=True)
        page = self.client.get(reverse('events:org_match_edit', args=[self.event.slug, a.pk]))
        self.assertContains(page, 'Swap with another match')
        html = page.content.decode()
        choices = html[html.index('id="id_other"'):html.index('</select>', html.index('id="id_other"'))]
        self.assertIn(f'<option value="{b.pk}">', choices)
        self.assertNotIn(f'<option value="{a.pk}">', choices)

    def test_only_managers_can_swap(self):
        a, b = self.pair(same_slot=True)
        before = self.place(a)
        scorer = make_user('scorer')
        add_role(self.event, scorer)
        for u in (scorer, self.teams[0].player1, make_user('other', organizer=True)):
            self.client.login(username=u.username, password=PASSWORD)
            self.assertEqual(self.swap(a, b).status_code, 404)
        self.assertEqual(self.place(a), before)


class CourtViewTests(Base):
    def test_managers_move_or_swap_from_the_court_view_and_come_back(self):
        self.publish()
        courts = reverse('events:org_courts', args=[self.event.slug])
        page = self.client.get(courts)
        a = self.week.matches.order_by('slot_index', 'court').first()
        edit = reverse('events:org_match_edit', args=[self.event.slug, a.pk]) + '?from=courts'
        self.assertContains(page, edit)
        r = self.client.get(edit)
        self.assertContains(r, 'name="from" value="courts"')
        self.assertContains(r, f'href="{courts}?meeting=1"')
        used = set(self.week.matches.values_list('slot_index', 'court'))
        s, c = next((s, c) for s in range(self.week.slot_count) for c in (1, 2, 3) if (s, c) not in used)
        r = self.client.post(edit, {'slot_index': s, 'court': c, 'a1': a.a1_id, 'b1': a.b1_id, 'reschedule_note': '', 'from': 'courts'})
        self.assertRedirects(r, f'{courts}?meeting=1')
        b = self.week.matches.exclude(pk=a.pk).first()
        r = self.client.post(reverse('events:org_match_swap', args=[self.event.slug, b.pk]), {'other': a.pk, 'from': 'courts'})
        self.assertIn(r.url, (f'{courts}?meeting=1', reverse('events:org_match_edit', args=[self.event.slug, b.pk]) + '?from=courts'))

    def test_scorekeepers_see_no_edit_link(self):
        self.publish()
        scorer = make_user('scorer')
        add_role(self.event, scorer)
        self.client.login(username=scorer.username, password=PASSWORD)
        self.assertNotContains(self.client.get(reverse('events:org_courts', args=[self.event.slug])), 'Move / swap')

    def test_finished_matches_have_no_edit_link(self):
        self.publish()
        a = self.week.matches.first()
        scoring.record_score(a, self.director, 11, 4)
        page = self.client.get(reverse('events:org_courts', args=[self.event.slug]))
        self.assertNotContains(page, reverse('events:org_match_edit', args=[self.event.slug, a.pk]))


class UpcomingTests(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.me = self.teams[0].player1
        self.mine = sorted((m for m in self.week.matches.all() if self.teams[0].pk in m.entry_ids()), key=lambda m: m.slot_index)
        self.client.login(username=self.me.username, password=PASSWORD)

    def page(self):
        return self.client.get(reverse('events:my_events'))

    def test_every_upcoming_match_is_listed_with_time_court_and_opponents(self):
        from html import unescape
        html = unescape(self.page().content.decode())
        for m in self.mine:
            rival = m.b1 if m.a1_id == self.teams[0].pk else m.a1
            self.assertIn(rival.name, html)
            self.assertIn(f'Court {m.court}', html)
            self.assertIn(scheduling.fmt_time(m.start_time), html)
        self.assertIn('Full schedule', html)

    def test_changed_match_is_marked_until_the_update_is_read(self):
        Alert.objects.all().delete()
        later = self.mine[1]
        used = set(self.week.matches.values_list('slot_index', 'court'))
        s, c = next((s, c) for s in range(self.week.slot_count - 1, 0, -1) for c in (1, 2, 3) if (s, c) not in used)
        self.client.login(username=self.director.username, password=PASSWORD)
        self.client.post(reverse('events:org_match_edit', args=[self.event.slug, later.pk]),
                         {'slot_index': s, 'court': c, 'a1': later.a1_id, 'b1': later.b1_id, 'reschedule_note': ''})
        self.client.login(username=self.me.username, password=PASSWORD)
        html = self.page().content.decode()
        self.assertEqual(html.count('chip new">Updated'), 1)
        self.assertIn('chip new">Updated', self.client.get(reverse('events:me', args=[self.event.slug])).content.decode())
        self.client.post(reverse('events:alerts'))
        self.assertNotIn('Updated', self.page().content.decode())
        self.assertIn('Rescheduled', self.page().content.decode())

    def test_cancelled_upcoming_match_is_shown_as_cancelled(self):
        match_changes.cancel(self.mine[1], self.director, 'Rain')
        html = self.page().content.decode()
        self.assertIn('is-cancelled', html)
        self.assertIn('Cancelled', html)

    def test_only_published_and_upcoming_matches(self):
        draft = make_meeting(self.event, 2, day=day(5))
        hidden = add_match(draft, self.div, self.teams[0], self.teams[3])
        past = make_meeting(self.event, 3, day=day(-2))
        Meeting.objects.filter(pk=past.pk).update(status=Meeting.PUBLISHED)
        old = add_match(past, self.div, self.teams[0], self.teams[4], 0, 1)
        info = self.page().context['mine'][0]['info']
        listed = [info['match']] + [r['m'] for r in info['later']]
        self.assertNotIn(hidden, listed)
        self.assertNotIn(old, listed)
        self.assertEqual(listed, self.mine)

    def test_one_match_only_shows_no_extra_list(self):
        Match.objects.filter(pk=self.mine[1].pk).delete()
        self.assertNotContains(self.page(), 'Full schedule')

    def test_someone_elses_changes_are_not_marked_for_me(self):
        Alert.objects.all().delete()
        Alert.objects.create(user=self.teams[1].player1, event=self.event, kind='moved', text='x', match=self.mine[1])
        self.assertNotContains(self.page(), 'Updated')
