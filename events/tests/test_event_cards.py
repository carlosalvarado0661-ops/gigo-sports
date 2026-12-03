"""Event listing cards: dates, schedule status, spots and actions."""
import re

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import Division, Entry, Event, EventRole, Match, Meeting, Sport
from events.services import cards, players, registration, scheduling
from events.templatetags.pb import ICONS, SPORT_ICONS, sport_icon
from .factories import PASSWORD, add_players, add_role, add_teams, make_division, make_event, make_meeting, make_user
from .test_reliability import day


class Base(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, name='Club Open', start_date=day(5))
        self.div = make_division(self.event, capacity=8)
        self.user = make_user('pat', 'Pat Player')

    def login(self, user=None):
        self.client.login(username=(user or self.user).username, password=PASSWORD)

    def pages(self):
        return [self.client.get(reverse('events:sport_home', args=['pickleball'])),
                self.client.get(reverse('events:public_events'), follow=True)]

    def card(self, event=None, user=None):
        event = Event.objects.prefetch_related('meetings', 'divisions').get(pk=(event or self.event).pk)
        return cards.build([event], user or self.user)[0]

    def week(self, number=1, offset=5, publish=True, event=None):
        m = make_meeting(event or self.event, number, day=day(offset), matches_per_entry=1)
        scheduling.generate_meeting(m)
        if publish:
            scheduling.publish_meeting(m)
        return m


class ScheduleStatusTests(Base):
    def test_nothing_published_says_so_and_shows_no_time(self):
        add_teams(self.div, 4)
        self.week(publish=False)
        for page in self.pages():
            self.assertContains(page, 'Schedule not published yet')
            self.assertNotContains(page, '6:00 PM')
            self.assertNotContains(page, 'Week 1')           # drafts stay private

    def test_an_event_with_no_dates_planned_can_be_listed(self):
        self.assertEqual(self.card()['schedule_label'], 'Schedule not published yet')
        for page in self.pages():
            self.assertContains(page, 'Club Open')

    def test_published_league_names_the_week_and_its_start_but_never_a_court(self):
        add_teams(self.div, 4)
        self.week()
        for page in self.pages():
            self.assertContains(page, 'Week 1 schedule published')
            self.assertContains(page, '<strong class="ec-time">6:00 PM</strong>', html=False)   # when the session starts
            self.assertNotContains(page, 'Court 1')

    def test_single_session_tournament_just_says_published(self):
        Event.objects.filter(pk=self.event.pk).update(kind='tournament')
        add_teams(self.div, 4)
        self.week()
        self.assertEqual(self.card()['schedule_label'], 'Schedule published')

    def test_next_week_waiting_today_and_finished(self):
        add_teams(self.div, 4)
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-9), end_date=day(20), status=Event.STATUS_LIVE)
        w = self.week(offset=-2)
        self.assertEqual(self.card()['schedule_label'], 'Next schedule not published yet')
        Meeting.objects.filter(pk=w.pk).update(date=day(0))
        self.assertEqual(self.card()['schedule_label'], 'Week 1 is today')
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_COMPLETED)
        self.assertEqual(self.card()['schedule_label'], 'Event finished')

    def test_times_courts_and_opponents_appear_inside_the_event_once_published(self):
        mine = add_teams(self.div, 4)[0].player1
        w = self.week(publish=False)
        schedule, me = reverse('events:schedule', args=[self.event.slug]), reverse('events:me', args=[self.event.slug])
        self.login(mine)
        overview = self.client.get(self.event.get_absolute_url())
        self.assertContains(overview, 'Schedule not published yet')
        for url in (schedule, me, reverse('events:my_events')):
            self.assertNotContains(self.client.get(url), '6:00 PM')
        scheduling.publish_meeting(w)
        self.assertNotContains(self.client.get(self.event.get_absolute_url()), 'Schedule not published yet')
        m = w.matches.filter(lineup__user=mine).first()
        for url in (self.event.get_absolute_url(), me, reverse('events:my_events')):
            page = self.client.get(url)
            self.assertContains(page, scheduling.fmt_time(m.start_time))
            self.assertContains(page, f'Court {m.court}')
            rival = m.b1 if m.a1.player1_id == mine.pk else m.a1
            self.assertContains(page, rival.player1.player.display_name)
        self.assertContains(self.client.get(schedule), 'Court 1')


class DateGroupTests(Base):
    def groups(self, page='open_groups'):
        return self.client.get(reverse('events:sport_home', args=['pickleball'])).context[page]

    def test_grouped_by_event_date_in_order(self):
        for name, offset in (('Zed', 5), ('Alpha', 5), ('Early', 2), ('Later', 30)):
            make_event(self.director, name=name, start_date=day(offset))
        self.assertEqual([(g['date'], [c['event'].name for c in g['items']]) for g in self.groups()], [
            (day(2), ['Early']), (day(5), ['Alpha', 'Club Open', 'Zed']), (day(30), ['Later'])])

    def test_sections_are_collapsible_and_open(self):
        html = self.client.get(reverse('events:sport_home', args=['pickleball'])).content.decode()
        self.assertEqual(len(re.findall(r'<details class="day"[^>]*\bopen\b', html)), 1)
        self.assertIn('1 event</span>', html)

    def test_event_under_way_is_listed_under_its_next_date(self):
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-7), end_date=day(20))
        make_meeting(self.event, 1, day=day(-7))
        make_meeting(self.event, 2, day=day(3))
        self.assertEqual([g['date'] for g in self.groups()], [day(3)])

    def test_event_under_way_with_no_next_date_says_started(self):
        Event.objects.filter(pk=self.event.pk).update(start_date=day(-7), end_date=day(20))
        self.assertContains(self.client.get(reverse('events:sport_home', args=['pickleball'])), 'Started ')

    def test_past_events_are_collapsed_newest_first(self):
        for name, offset in (('Old', -40), ('Recent', -10)):
            make_event(self.director, name=name, start_date=day(offset), status=Event.STATUS_COMPLETED)
        page = self.client.get(reverse('events:public_events'), follow=True)
        self.assertEqual([g['items'][0]['event'].name for g in page.context['completed']], ['Recent', 'Old'])
        self.assertEqual(len(re.findall(r'<details class="day" data-day="past-[^"]*" >', page.content.decode())), 2)

    def test_closed_and_ended_events_are_not_open(self):
        Event.objects.filter(pk=self.event.pk).update(registration_status=Event.REG_CLOSED)
        self.assertEqual(self.groups(), [])
        self.assertContains(self.client.get(reverse('events:sport_home', args=['pickleball'])), 'No events are open')


class AvailabilityTests(Base):
    def level(self, capacity, taken):
        d = Division(event=self.event, capacity=capacity)
        d.counted_spots = taken
        return d.availability

    def test_levels(self):
        for capacity, taken, level in ((8, 0, 'open'), (8, 5, 'open'), (8, 6, 'limited'), (8, 7, 'last'), (8, 8, 'full'),
                                       (40, 29, 'open'), (40, 30, 'limited'), (40, 39, 'last'), (5, 0, 'open'), (5, 3, 'limited'),
                                       (2, 0, 'open'), (2, 1, 'last'), (1, 0, 'last'), (3, 1, 'limited')):
            self.assertEqual(self.level(capacity, taken), level, (capacity, taken))

    def test_every_division_has_its_own_spots_colour_and_action(self):
        add_teams(self.div, 3)
        solo = make_division(self.event, fmt=Division.SCRAMBLE, capacity=4, level='beginner')
        add_players(solo, 3, prefix='s')
        full = make_division(self.event, fmt=Division.SCRAMBLE, capacity=4, level='advanced')
        add_players(full, 4, prefix='f')
        got = {row['d'].pk: (row['label'], row['level'], row['action']) for row in self.card()['divisions']}
        self.assertEqual(got, {self.div.pk: ('5 of 8 team spots left', 'open', 'join'),
                               solo.pk: ('1 of 4 player spots left', 'last', 'join'), full.pk: ('Full', 'full', 'full')})
        join = reverse('events:join', args=[self.event.slug])
        for page in self.pages():
            for text in ('5 of 8 team spots left', '1 of 4 player spots left', 'Full', f'{join}?d={solo.pk}', f'{join}?d={self.div.pk}',
                         'avail open', 'avail last', 'avail full'):
                self.assertContains(page, text)
            self.assertNotContains(page, f'{join}?d={full.pk}')

    def test_joining_from_the_card_really_registers(self):
        solo = make_division(self.event, fmt=Division.SCRAMBLE, capacity=4, level='beginner')
        self.login()
        url = f"{reverse('events:join', args=[self.event.slug])}?d={solo.pk}"
        self.assertContains(self.pages()[0], url)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(reverse('events:join', args=[self.event.slug]), {'division': solo.pk})
        self.assertTrue(Entry.objects.filter(division=solo, player1=self.user).exists())
        for page in self.pages():
            self.assertContains(page, '3 of 4 player spots left')
            self.assertContains(page, 'Joined')
            self.assertNotContains(page, url)
        self.assertEqual({r['d'].pk: r['action'] for r in self.card()['divisions']}, {self.div.pk: 'join', solo.pk: 'mine'})

    def test_joined_is_only_for_confirmed_active_players(self):
        e, _ = registration.register(make_user('cap'), self.div, partner=self.user.email)
        self.assertEqual(self.card()['divisions'][0]['action'], 'join')       # invited, not accepted yet
        Entry.objects.filter(pk=e.pk).update(partner_status=Entry.CONFIRMED)
        self.assertEqual(self.card()['divisions'][0]['action'], 'mine')
        Entry.objects.filter(pk=e.pk).update(status=Entry.WITHDRAWN)
        self.assertEqual(self.card()['divisions'][0]['action'], 'join')

    def test_closed_registration_offers_no_join(self):
        add_teams(self.div, 2)
        Event.objects.filter(pk=self.event.pk).update(registration_status=Event.REG_CLOSED)
        page = self.pages()[1]
        for text in ('2 teams joined', 'Registration closed', 'avail closed'):
            self.assertContains(page, text)
        self.assertNotContains(page, reverse('events:join', args=[self.event.slug]))

    def test_event_without_divisions_lists_without_join(self):
        self.div.delete()
        for page in self.pages():
            self.assertContains(page, 'Divisions will be announced soon')


class CardDesignTests(Base):
    def test_card_links_to_the_event_and_labels_its_controls(self):
        for page in self.pages():
            self.assertContains(page, f'class="ec-go" href="{self.event.get_absolute_url()}" aria-label="Details of Club Open"')
            self.assertContains(page, f'aria-label="Join {self.div.name}, Club Open"')
            self.assertContains(page, '<span>Pickleball</span>')

    def test_no_prices(self):
        for page in self.pages():
            for word in ('$', 'price', 'Price', 'payment', 'Fee'):
                self.assertNotContains(page, word)

    def test_each_sport_has_its_own_icon_and_others_fall_back(self):
        seen = {str(sport_icon(Sport(slug=s, icon='ball'))) for s in SPORT_ICONS}
        self.assertEqual(len(seen), len(SPORT_ICONS))
        self.assertIn(ICONS['ball'], str(sport_icon(Sport(slug='curling', icon='ball'))))
        self.assertIn(ICONS['paddle'], str(sport_icon(Sport(slug='curling', icon='paddle'))))
        self.assertIn(ICONS['ball'], str(sport_icon(Sport(slug='curling', icon='missing'))))

    def test_another_sport_uses_the_same_card(self):
        tennis = Sport.objects.create(name='Tennis', slug='tennis')
        make_division(make_event(self.director, name='Baseline Cup', sport=tennis))
        page = self.client.get(reverse('events:sport_home', args=['tennis']))
        self.assertContains(page, SPORT_ICONS['tennis'])
        self.assertContains(page, 'Baseline Cup')
        self.assertNotContains(page, 'Club Open')

    def test_names_are_escaped(self):
        Event.objects.filter(pk=self.event.pk).update(name='<script>x</script>', venue='<b>v</b>')
        for page in self.pages():
            self.assertNotContains(page, '<script>x')
            self.assertNotContains(page, '<b>v')


class PreservedTests(Base):
    def test_private_events_stay_off_the_lists(self):
        Event.objects.filter(pk=self.event.pk).update(visibility=Event.VIS_PRIVATE)
        for page in self.pages():
            self.assertNotContains(page, 'Club Open')
        self.login()
        add_role(self.event, self.user, EventRole.SCOREKEEPER)
        self.assertContains(self.pages()[1], 'Private')

    def test_draft_events_are_never_listed(self):
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_DRAFT)
        for page in self.pages():
            self.assertNotContains(page, 'Club Open')

    def test_home_keeps_join_code_live_standings_and_my_events(self):
        add_teams(self.div, 4)
        Event.objects.filter(pk=self.event.pk).update(status=Event.STATUS_LIVE)
        solo = make_division(self.event, fmt=Division.SCRAMBLE, capacity=4, level='beginner')
        registration.register(self.user, solo)
        w = self.week(offset=0)
        m = w.matches.filter(division=self.div).first()
        Match.objects.filter(pk=m.pk).update(status=Match.COMPLETED, score_a=11, score_b=3, score_entered_at=timezone.now())
        self.login()
        html = self.pages()[0].content.decode()
        for text in ('Have a join code?', 'name="code"', 'Standings ·', 'My events', 'Live now'):
            self.assertIn(text, html)
        order = [html.index(t) for t in ('id="open-h"', 'id="mine-h"', 'id="live-h"')]
        self.assertEqual(order, sorted(order))

    def test_open_list_still_hides_other_sports_and_private(self):
        make_event(self.director, name='Hidden', visibility=Event.VIS_PRIVATE)
        self.assertEqual([e.name for e in players.open_for_registration(self.event.sport)], ['Club Open'])
