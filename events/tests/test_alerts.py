"""In-app updates when someone's match changes."""
import re
from datetime import time

from django.test import TestCase
from django.urls import reverse

from events.models import Alert, Division, Entry, Event, Match, Meeting
from events.services import alerts, match_changes, playoffs, roster, scheduling, scoring
from .factories import PASSWORD, add_players, add_role, add_teams, make_division, make_event, make_meeting, make_user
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
        return self.client.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'confirm': self.digest()})

    def digest(self):
        from events.services import review
        return review.review(Meeting.objects.get(pk=self.week.pk))['digest']

    def of(self, user):
        return list(Alert.objects.filter(user=user).order_by('pk').values_list('kind', 'text'))

    def players(self, match):
        return [l.user for l in match.lineup.all() if l.user]

    def free(self, meeting=None):
        meeting = meeting or self.week
        used = set(meeting.matches.values_list('slot_index', 'court'))
        return next((s, c) for s in range(meeting.slot_count) for c in (1, 2, 3) if (s, c) not in used)

    def edit(self, m, **over):
        data = {'slot_index': m.slot_index if m.slot_index is not None else '', 'court': m.court or '', 'a1': m.a1_id,
                'b1': m.b1_id, 'reschedule_note': m.reschedule_note} | over
        return self.client.post(reverse('events:org_match_edit', args=[self.event.slug, m.pk]), data, follow=True)


class DraftTests(Base):
    def test_nothing_while_the_week_is_a_draft(self):
        m = self.week.matches.first()
        s, c = self.free()
        self.edit(m, slot_index=s, court=c)
        match_changes.cancel(self.week.matches.last(), self.director)
        self.assertEqual(Alert.objects.count(), 0)

    def test_publishing_tells_each_player_once_with_their_first_match(self):
        self.publish()
        player = self.teams[0].player1
        got = self.of(player)
        self.assertEqual(len(got), 1)
        kind, text = got[0]
        first = min((m for m in self.week.matches.all() if self.teams[0].pk in m.entry_ids()), key=lambda m: m.slot_index)
        self.assertEqual(kind, 'published')
        self.assertIn('Session 1 schedule is out: you play 2 matches', text)
        self.assertIn(f'{scheduling.fmt_time(first.start_time)}, Court {first.court}', text)
        self.assertEqual(Alert.objects.count(), 12)       # 6 teams of 2 people
        self.assertFalse(Alert.objects.filter(user=self.director).exists())

    def test_draft_event_tells_nobody(self):
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_DRAFT)
        self.publish()
        self.assertEqual(Alert.objects.count(), 0)


class PublishedTests(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        Alert.objects.all().delete()
        self.m = self.week.matches.order_by('slot_index', 'court').first()
        self.people = self.players(self.m)

    def test_moving_a_match_tells_its_four_players_what_changed(self):
        old = f'{scheduling.fmt_time(self.m.start_time)}, Court {self.m.court}'
        s, c = self.free()
        self.edit(self.m, slot_index=s, court=c)
        self.m.refresh_from_db()
        self.assertEqual(Alert.objects.count(), 4)
        for user in self.people:
            (kind, text), = self.of(user)
            self.assertEqual(kind, 'moved')
            self.assertIn(f'now {self.m.meeting.date:%a, %b} {self.m.meeting.date.day}, {scheduling.fmt_time(self.m.start_time)}, Court {c}', text)
            self.assertIn(f'It was ', text)
            self.assertIn(old, text)
        other = self.m.b1.player1 if self.m.a1.player1 in self.people[:1] else self.m.a1.player1
        self.assertIn('match against', self.of(self.people[0])[0][1])

    def test_court_only_change(self):
        free = next(c for c in (1, 2, 3) if not self.week.matches.filter(slot_index=self.m.slot_index, court=c).exists()) \
            if self.week.matches.filter(slot_index=self.m.slot_index).count() < 3 else None
        if free is None:
            self.week.matches.filter(slot_index=self.m.slot_index).exclude(pk=self.m.pk).first().delete()
            Alert.objects.all().delete()
            free = next(c for c in (1, 2, 3) if not self.week.matches.filter(slot_index=self.m.slot_index, court=c).exists())
        self.edit(self.m, court=free)
        self.assertIn(f'Court {free}', self.of(self.people[0])[0][1])

    def test_refused_change_tells_nobody(self):
        other = self.week.matches.filter(slot_index=self.m.slot_index).exclude(pk=self.m.pk).first()
        r = self.edit(other, court=self.m.court)
        self.assertContains(r, 'Not saved')
        self.assertEqual(Alert.objects.count(), 0)

    def test_saving_without_changes_tells_nobody(self):
        self.edit(self.m)
        self.assertEqual(Alert.objects.count(), 0)

    def test_new_start_time_for_the_session_is_one_alert_per_person(self):
        data = {'m-date': self.week.date.isoformat(), 'm-start_time': '19:00', 'm-end_time': '23:00', 'm-courts': '3',
                'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '', 'then': 'save'}
        for p in self.week.plans.all():
            data |= {f'p{p.pk}-rule': 'count', f'p{p.pk}-matches_per_entry': '2', f'p{p.pk}-total_matches': '',
                     f'p{p.pk}-target_choice': '', f'p{p.pk}-rematch_policy': 'avoid_meeting'}
        self.client.post(reverse('events:org_meeting', args=[self.event.slug, 1]), data)
        player = self.teams[0].player1
        got = self.of(player)
        self.assertEqual([k for k, _ in got], ['moved', 'moved'])
        self.assertTrue(all('PM' in t for _, t in got))
        self.assertEqual(Alert.objects.count(), 24)

    def test_many_changes_for_one_person_become_one_alert(self):
        event = make_event(self.director, name='Round Robin', kind='tournament', start_date=day(5))
        div = make_division(event, capacity=4)
        teams = add_teams(div, 4, prefix='r')
        w = make_meeting(event, 1, rule='rr1', end=time(23), day=day(5))
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        with alerts.watch(event, self.director):
            scheduling.save_settings(w, lambda: Meeting.objects.filter(pk=w.pk).update(start_time=time(19)))
        got = self.of(teams[0].player1)
        self.assertEqual(len(got), 1)
        self.assertIn('Session 1 changed: 3 of your matches are different. Your next one is', got[0][1])

    def test_cancel_and_restore(self):
        self.client.post(reverse('events:org_match_cancel', args=[self.event.slug, self.m.pk]), {'note': 'Rain'})
        (kind, text), = self.of(self.people[0])
        self.assertEqual(kind, 'cancelled')
        self.assertTrue(text.startswith('Cancelled: your match against') and text.endswith('Rain'))
        self.client.post(reverse('events:org_match_cancel', args=[self.event.slug, self.m.pk]), {'action': 'restore'})
        self.assertTrue(self.of(self.people[0])[-1][1].startswith('Back on:'))

    def test_moved_to_another_date(self):
        self.client.post(reverse('events:org_match_move', args=[self.event.slug, self.m.pk]),
                         {'date': day(6).isoformat(), 'start_time': '10:00', 'court': '1'})
        text = self.of(self.people[0])[0][1]
        self.assertIn(f'{day(6):%a, %b} {day(6).day}, 10:00 AM, Court 1', text)

    def test_removed_and_added(self):
        self.client.post(reverse('events:org_match_delete', args=[self.event.slug, self.m.pk]))
        self.assertIn('was removed from your schedule', self.of(self.people[0])[0][1])
        self.client.post(reverse('events:org_match_add', args=[self.event.slug, 1]), {
            'division': self.div.pk, 'slot_index': self.week.slot_count - 1, 'court': 1, 'a1': self.teams[0].pk, 'b1': self.teams[5].pk, 'reschedule_note': ''})
        got = self.of(self.teams[0].player1)
        self.assertTrue(got[-1][1].startswith('New match against T5 A & T5 B'))

    def test_new_opponent(self):
        self.edit(self.m, slot_index=self.week.slot_count - 1, court=1)       # a time when everyone is free
        Alert.objects.all().delete()
        self.m.refresh_from_db()
        other = next(t for t in self.teams if t.pk not in self.m.entry_ids())
        self.edit(self.m, b1=other.pk)
        kept = self.m.a1.player1
        self.assertIn(f'now against {other.name}', self.of(kept)[0][1])
        self.assertIn('was removed', self.of(self.m.b1.player1)[0][1])
        self.assertTrue(self.of(other.player1)[0][1].startswith('New match'))

    def test_withdrawal_tells_the_opponents(self):
        team = self.teams[0]
        self.client.post(reverse('events:org_withdraw', args=[self.event.slug, team.pk]))
        rivals = {m.b1.player1 if m.a1_id == team.pk else m.a1.player1 for m in self.week.matches.all() if team.pk in m.entry_ids()}
        for user in rivals:
            self.assertTrue(any('will not be played: forfeit' in t for _, t in self.of(user)))
        self.assertFalse(Alert.objects.filter(user=team.player1, text__contains='team changed').exists())

    def test_substitute_is_told_and_replaced_player_too(self):
        sub = make_user('sub', 'Sam Sub')
        team = self.teams[0]
        old = team.player2
        self.client.post(reverse('events:org_substitute', args=[self.event.slug, team.pk]),
                         {'slot': 'player2', 'substitute': sub.email, 'confirm': '1'})
        self.assertTrue(self.of(sub) and all(k == 'new' for k, _ in self.of(sub)))
        self.assertTrue(all(k == 'removed' for k, _ in self.of(old)))
        self.assertTrue(any(k == 'lineup' and 'team changed' in t for k, t in self.of(team.player1)))

    def test_preview_tells_nobody_until_published(self):
        data = {'m-date': self.week.date.isoformat(), 'm-start_time': '18:00', 'm-end_time': '22:00', 'm-courts': '3',
                'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '', 'then': 'generate'}
        for p in self.week.plans.all():
            data |= {f'p{p.pk}-rule': 'count', f'p{p.pk}-matches_per_entry': '3', f'p{p.pk}-total_matches': '',
                     f'p{p.pk}-target_choice': '', f'p{p.pk}-rematch_policy': 'avoid_meeting'}
        self.client.post(reverse('events:org_meeting', args=[self.event.slug, 1]), data)
        self.assertEqual(Alert.objects.count(), 0)
        w = Meeting.objects.get(pk=self.week.pk)
        self.client.post(reverse('events:org_meeting_proposal', args=[self.event.slug, 1]),
                         {'action': 'publish', 'confirm': w.proposal['review']['digest']})
        self.assertTrue(Alert.objects.exists())
        self.assertTrue(all(Alert.objects.filter(user=t.player1).exists() for t in self.teams))

    def test_unpublish_says_it_is_hidden(self):
        self.client.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'action': 'unpublish'})
        self.assertEqual(self.of(self.people[0]), [('hidden', 'Session 1 is being changed and is hidden for now.')])

    def test_playoff_winner_learns_their_next_match(self):
        event = make_event(self.director, name='Bracket', kind='tournament', start_date=day(4))
        div = make_division(event, capacity=4, playoff_size=4)
        teams = add_teams(div, 4, prefix='k')
        w = make_meeting(event, 1, rule='rr1', end=time(23), day=day(4))
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        for m in w.matches.all():
            a = m.a1.spot < m.b1.spot
            scoring.record_score(m, self.director, 11 if a else 2, 2 if a else 11)
        playoffs.publish_seeds(div, [t.pk for t in teams])
        Alert.objects.all().delete()
        semi = div.matches.get(stage=Match.PLAYOFF, playoff_round=1, bracket_position=0)
        self.client.post(reverse('events:match_score', args=[semi.pk]), {'action': 'score', 'score_a': 11, 'score_b': 3})
        got = self.of(semi.a1.player1)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0][1].startswith('New playoff match'))
        self.assertFalse(Alert.objects.filter(user=semi.b1.player1).exists())

    def test_past_matches_change_quietly(self):
        Meeting.objects.filter(pk=self.week.pk).update(date=day(-2))
        Match.objects.filter(pk=self.m.pk).update(court=None, slot_index=None)
        s, c = self.free()
        self.edit(Match.objects.get(pk=self.m.pk), slot_index=s, court=c)
        self.assertEqual(Alert.objects.count(), 0)

    def test_the_person_who_made_the_change_is_not_told(self):
        me = self.people[0]
        add_role(self.event, me, 'coadmin')
        self.client.login(username=me.username, password=PASSWORD)
        s, c = self.free()
        self.edit(self.m, slot_index=s, court=c)
        self.assertEqual(self.of(me), [])
        self.assertEqual(Alert.objects.count(), 3)

    def test_newer_change_replaces_an_unread_one(self):
        for _ in range(2):
            s, c = self.free()
            self.edit(Match.objects.get(pk=self.m.pk), slot_index=s, court=c)
        self.assertEqual(len(self.of(self.people[0])), 1)

    def test_guests_are_never_alerted(self):
        Entry.objects.filter(pk=self.teams[0].pk).update(player2=None, player2_name='Guest Gal')
        from events.services.lineups import refresh_entry_lineups
        refresh_entry_lineups(Entry.objects.get(pk=self.teams[0].pk))
        Alert.objects.all().delete()
        m = next(x for x in self.week.matches.all() if self.teams[0].pk in x.entry_ids())
        s, c = self.free()
        self.edit(m, slot_index=s, court=c)
        self.assertEqual(Alert.objects.count(), 3)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.me = self.teams[0].player1
        self.client.login(username=self.me.username, password=PASSWORD)

    def test_badge_strip_list_and_reading(self):
        home = self.client.get(reverse('events:my_events'))
        self.assertContains(home, 'aria-label="1 new"')
        self.assertContains(home, '1 new update')
        page = self.client.get(reverse('events:alerts'))
        self.assertContains(page, 'schedule is out')
        self.assertContains(page, 'Mark all as read')
        alert = Alert.objects.get(user=self.me)
        r = self.client.get(reverse('events:alert_open', args=[alert.pk]))
        self.assertRedirects(r, reverse('events:me', args=[self.event.slug]))
        self.assertIsNotNone(Alert.objects.get(pk=alert.pk).read_at)
        self.assertNotContains(self.client.get(reverse('events:my_events')), 'new update')

    def test_mark_all_read(self):
        self.client.post(reverse('events:alerts'))
        self.assertFalse(Alert.objects.filter(user=self.me, read_at=None).exists())
        self.assertTrue(Alert.objects.filter(user=self.teams[1].player1, read_at=None).exists())

    def test_nobody_can_see_or_open_someone_elses(self):
        theirs = Alert.objects.get(user=self.teams[1].player1)
        self.assertEqual(self.client.get(reverse('events:alert_open', args=[theirs.pk])).status_code, 404)
        page = self.client.get(reverse('events:alerts')).content.decode()
        page = re.sub(r'name="csrfmiddlewaretoken" value="[^"]*"', '', page)   # random: contains T1 1.6% of the time
        self.assertNotIn('T1', page)
        self.assertIsNone(Alert.objects.get(pk=theirs.pk).read_at)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('events:alerts')).status_code, 302)

    def test_withdrawn_player_is_sent_to_the_event_page(self):
        alert = Alert.objects.get(user=self.me)
        Entry.objects.filter(pk=self.teams[0].pk).update(status=Entry.WITHDRAWN)
        self.assertRedirects(self.client.get(reverse('events:alert_open', args=[alert.pk])), self.event.get_absolute_url())

    def test_text_is_escaped(self):
        Alert.objects.create(user=self.me, event=self.event, kind='moved', text='<script>x</script>')
        page = self.client.get(reverse('events:alerts'))
        self.assertNotContains(page, '<script>x')
        self.assertContains(page, '&lt;script&gt;')


class RobustnessTests(Base):
    def test_a_failed_change_leaves_no_alert_and_no_change(self):
        self.publish()
        Alert.objects.all().delete()
        m = self.week.matches.first()
        before = (m.slot_index, m.court)
        try:
            with alerts.watch(self.event):
                s, c = self.free()
                Match.objects.filter(pk=m.pk).update(slot_index=s, court=c)
                raise RuntimeError('boom')
        except RuntimeError:
            pass
        m.refresh_from_db()
        self.assertEqual(((m.slot_index, m.court)), before)
        self.assertEqual(Alert.objects.count(), 0)

    def test_old_alerts_are_cleared(self):
        from datetime import timedelta
        from django.utils import timezone
        u = self.teams[0].player1
        Alert.objects.create(user=u, event=self.event, kind='moved', text='old', created_at=timezone.now() - timedelta(days=120))
        self.publish()
        self.assertFalse(Alert.objects.filter(text='old').exists())
