"""Many clubs: discovery by place, club pages, one player account, eligibility, club staff, schedule changes.

The four acceptance scenarios of the multi-club plan are the classes named Scenario*.
"""
import importlib
import io
from datetime import time, timedelta

import segno
from django.apps import apps
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import URLPattern, reverse
from django.utils import timezone

from events import urls as event_urls
from events.models import Alert, City, Club, ClubFollow, ClubRole, Division, Entry, Event, Match, Meeting
from events.permissions import can_manage, can_view, is_organizer
from events.services import organizers, partners, registration, scheduling
from users.models import Attempt
from .factories import PASSWORD, add_players, add_teams, make_city, make_club, make_division, make_event, make_meeting, make_user
from .test_reliability import add_match

HOME = '/sports/pickleball/'


def day(n):
    return timezone.localdate() + timedelta(days=n)


def login(client, user):
    client.login(username=user.username, password=PASSWORD)
    return client


class TwoClubs(TestCase):
    """Waco Regional (the pilot club, in Waco) and a Dallas club, each with a director and events."""

    def setUp(self):
        self.waco_city, self.dallas_city = City.pilot(), make_city('Dallas')
        self.waco = Club.default()
        self.dallas = make_club('Dallas Pickleball Club', self.dallas_city, address='1 Main St, Dallas, TX')
        self.waco_director = make_user('wacodir', 'Wanda Waco')
        self.dallas_director = make_user('dallasdir', 'Dale Dallas')
        ClubRole.objects.create(club=self.waco, user=self.waco_director, role=ClubRole.DIRECTOR)
        ClubRole.objects.create(club=self.dallas, user=self.dallas_director, role=ClubRole.DIRECTOR)
        self.waco_event = make_event(self.waco_director, name='Waco Open', kind='tournament', host_club=self.waco,
                                     venue='Waco Regional Tennis & Fitness Center', city=self.waco_city, start_date=day(5))
        self.wdiv = make_division(self.waco_event, fmt=Division.SCRAMBLE, capacity=8)
        self.dallas_event = make_event(self.dallas_director, name='Dallas Classic', kind='tournament', host_club=self.dallas,
                                       venue='Reverchon Park', city=self.dallas_city, start_date=day(6))
        self.ddiv = make_division(self.dallas_event, fmt=Division.SCRAMBLE, capacity=8)
        self.private = make_event(self.dallas_director, name='Dallas Members Night', kind='tournament', host_club=self.dallas,
                                  venue='Reverchon Park', city=self.dallas_city, visibility=Event.VIS_PRIVATE, start_date=day(7))
        self.pdiv = make_division(self.private, fmt=Division.SCRAMBLE, capacity=8)

    def browse(self, area=None, user=None):
        c = Client()
        if area:
            c.cookies['gigo_city'] = area
        if user:
            login(c, user)
        return c


# --------------------------------------------------------------- scenario 1: newcomer discovery

class ScenarioNewcomerDiscovery(TwoClubs):
    def test_first_visit_shows_waco_events_without_any_club_or_account(self):
        page = Client().get(HOME)
        self.assertContains(page, 'Near Waco, TX')
        self.assertContains(page, 'Waco Open')
        self.assertNotContains(page, 'Dallas Classic')
        self.assertContains(page, 'Live now')
        self.assertContains(page, 'Open for registration')
        # The card: name, venue with city, host club linking to its page, division, spots, Join.
        self.assertContains(page, 'Waco Regional Tennis &amp; Fitness Center, Waco')
        self.assertContains(page, f'Hosted by <a href="{self.waco.get_absolute_url()}">Waco Regional Tennis &amp; Fitness Center</a>', html=False)
        self.assertContains(page, self.wdiv.name)
        self.assertContains(page, '8 of 8 player spots left')
        self.assertContains(page, f'{reverse("events:join", args=[self.waco_event.slug])}?d={self.wdiv.pk}')
        self.assertContains(page, 'Use my location')
        self.assertContains(page, 'data-locate')                      # hidden until JavaScript runs

    def test_choosing_a_city_is_remembered(self):
        c = Client()
        r = c.post(reverse('events:area'), {'area': 'dallas-tx', 'next': HOME})
        self.assertRedirects(r, HOME)
        self.assertEqual(r.cookies['gigo_city'].value, 'dallas-tx')
        for _ in range(2):                                             # still Dallas on the next visit
            page = c.get(HOME)
            self.assertContains(page, 'Near Dallas, TX')
            self.assertContains(page, 'Dallas Classic')
            self.assertNotContains(page, 'Waco Open')

    def test_a_city_we_do_not_serve_changes_nothing(self):
        c = self.browse('dallas-tx')
        r = c.post(reverse('events:area'), {'area': 'atlantis', 'next': HOME})
        self.assertNotIn('gigo_city', r.cookies)
        self.assertContains(c.get(HOME), 'Near Dallas, TX')

    def test_use_my_location_picks_the_nearest_city_and_saves_only_that(self):
        c = Client()
        r = c.post(reverse('events:area_locate'), {'lat': '31.55', 'lng': '-97.15', 'next': HOME})
        self.assertRedirects(r, HOME)
        self.assertEqual(r.cookies['gigo_city'].value, 'waco-tx')
        r = c.post(reverse('events:area_locate'), {'lat': '32.78', 'lng': '-96.80', 'next': HOME})
        self.assertEqual(r.cookies['gigo_city'].value, 'dallas-tx')
        self.assertFalse(any('32.78' in m.value or '96.80' in m.value for m in r.cookies.values()))
        page = c.get(HOME)
        self.assertContains(page, 'Showing events near Dallas, TX.')
        self.assertContains(page, 'Dallas Classic')

    def test_outside_the_supported_area_offers_a_city_or_everything_and_keeps_the_choice(self):
        c = self.browse('dallas-tx')
        r = c.post(reverse('events:area_locate'), {'lat': '40.71', 'lng': '-74.00', 'next': HOME})
        self.assertNotIn('gigo_city', r.cookies)
        page = c.get(r.url)
        self.assertContains(page, 'isn’t in your area yet')
        self.assertContains(page, 'Choose a city')
        self.assertContains(page, 'Browse all public events')
        self.assertContains(c.get(HOME), 'Near Dallas, TX')

    def test_location_denied_or_unreadable_keeps_the_choice(self):
        c = self.browse('dallas-tx')
        for bad in ({}, {'lat': 'x', 'lng': '1'}, {'lat': '91', 'lng': '0'}, {'lat': 'nan', 'lng': '0'}):
            r = c.post(reverse('events:area_locate'), {**bad, 'next': HOME})
            self.assertNotIn('gigo_city', r.cookies)
            self.assertIn('unavailable=1', r.url)
        self.assertContains(c.get(r.url), 'couldn’t get your location')
        self.assertContains(c.get(HOME), 'Near Dallas, TX')
        self.assertEqual(c.get(reverse('events:area_locate')).status_code, 405)    # never by a link

    def test_browse_all_and_the_events_page(self):
        c = Client()
        c.post(reverse('events:area'), {'area': 'all', 'next': HOME})
        page = c.get(HOME)
        self.assertContains(page, 'All public events')
        self.assertContains(page, 'Waco Open')
        self.assertContains(page, 'Dallas Classic')
        waco_only = self.browse('waco-tx').get('/events/')
        self.assertContains(waco_only, 'Waco Open')
        self.assertNotContains(waco_only, 'Dallas Classic')

    def test_filter_follows_the_venue_city_not_the_club(self):
        away = make_event(self.waco_director, name='Waco Goes to Dallas', kind='tournament', host_club=self.waco,
                          venue='Reverchon Park', city=self.dallas_city, start_date=day(8))
        make_division(away, fmt=Division.SCRAMBLE)
        self.assertNotContains(self.browse('waco-tx').get(HOME), 'Waco Goes to Dallas')
        self.assertContains(self.browse('dallas-tx').get(HOME), 'Waco Goes to Dallas')

    def test_an_event_without_a_venue_city_is_listed_only_under_all(self):
        Event.objects.filter(pk=self.waco_event.pk).update(city=None)
        self.assertNotContains(self.browse('waco-tx').get(HOME), 'Waco Open')
        self.assertContains(self.browse('all').get(HOME), 'Waco Open')

    def test_live_now_follows_the_area(self):
        Event.objects.filter(pk__in=[self.waco_event.pk, self.dallas_event.pk]).update(
            status=Event.STATUS_LIVE, start_date=timezone.localdate())
        waco = self.browse('waco-tx').get(HOME)
        self.assertContains(waco, 'View live')
        self.assertEqual(waco.content.decode().count('Dallas Classic'), 0)
        self.assertContains(self.browse('dallas-tx').get(HOME), 'Dallas Classic')

    def test_newcomer_finds_and_joins_in_two_taps_after_signing_up(self):
        c = Client()
        join = f'{reverse("events:join", args=[self.waco_event.slug])}?d={self.wdiv.pk}'
        self.assertContains(c.get(HOME), join)                                   # tap 1: Join on the card
        r = c.get(join)
        self.assertRedirects(r, f'{reverse("users:login")}?next={join.replace("?", "%3F").replace("=", "%3D")}',
                             fetch_redirect_response=False)
        r = c.post(reverse('users:register'), {'first_name': 'Nova', 'last_name': 'Reyes', 'email': 'nova@test.example',
                                               'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951',
                                               'next': join})
        self.assertRedirects(r, join, fetch_redirect_response=False)             # back to the same division
        page = c.get(join)
        self.assertContains(page, self.wdiv.name)
        self.assertContains(page, 'Hosted by')
        self.assertNotContains(page, 'name="confirm"')                           # no rules: nothing to tick
        r = c.post(join, {'division': self.wdiv.pk})                              # tap 2: Confirm
        self.assertRedirects(r, reverse('events:me', args=[self.waco_event.slug]), fetch_redirect_response=False)
        entry = Entry.objects.get(division=self.wdiv)
        self.assertEqual(entry.player1.email, 'nova@test.example')
        self.assertIsNone(entry.player1_confirmed_at)


# --------------------------------------------------------------- scenario 2: joining in another city

class ScenarioCrossCityJoin(TwoClubs):
    def setUp(self):
        super().setUp()
        self.player = make_user('wacoplayer', 'Pat Waco')
        ClubFollow.objects.create(user=self.player, club=self.waco, is_home=True)
        registration.register(self.player, self.wdiv)

    def test_waco_player_joins_dallas_by_code_and_sees_both_in_my_events(self):
        c = self.browse('waco-tx')
        invite = f'{reverse("events:invite", args=[self.dallas_event.join_code.lower()])}?d={self.ddiv.pk}'
        r = c.get(invite)                                                         # works outside the chosen city
        join = f'{reverse("events:join", args=[self.dallas_event.slug])}?d={self.ddiv.pk}'
        self.assertRedirects(r, join, fetch_redirect_response=False)
        self.assertIn(reverse('users:login'), c.get(join).url)                   # sign in first, then back here
        login(c, self.player)
        page = c.get(join)
        self.assertContains(page, 'Dallas Classic')
        self.assertContains(page, 'Hosted by <a href="/c/dallas-pickleball-club/">Dallas Pickleball Club</a>', html=False)
        c.post(join, {'division': self.ddiv.pk})
        self.assertTrue(Entry.objects.filter(division=self.ddiv, player1=self.player).exists())
        mine = c.get(reverse('events:my_events'))
        self.assertContains(mine, 'Waco Open')
        self.assertContains(mine, 'Dallas Classic')
        self.assertContains(mine, 'Home club')
        self.assertContains(c.get(HOME), 'Near Waco, TX')                         # the area did not change
        from events.services.standings import division_standings                  # standings stay per division
        self.assertEqual({r.entry.division_id for r in division_standings(self.ddiv)}, {self.ddiv.pk})

    def test_repeat_submission_says_already_registered_and_opens_the_entry(self):
        registration.register(self.player, self.ddiv)
        c = login(Client(), self.player)
        join = reverse('events:join', args=[self.dallas_event.slug])
        me = reverse('events:me', args=[self.dallas_event.slug])
        for r in (c.post(join, {'division': self.ddiv.pk}, follow=True), c.get(f'{join}?d={self.ddiv.pk}', follow=True)):
            self.assertEqual(r.redirect_chain[-1][0], me)
            self.assertContains(r, 'You’re already registered in')
        self.assertEqual(Entry.objects.filter(division=self.ddiv, player1=self.player).count(), 1)

    def test_closed_or_full_divisions_refuse(self):
        c = login(Client(), self.player)
        Event.objects.filter(pk=self.dallas_event.pk).update(registration_status=Event.REG_CLOSED)
        r = c.post(reverse('events:join', args=[self.dallas_event.slug]), {'division': self.ddiv.pk}, follow=True)
        self.assertContains(r, 'Registration is closed')
        Event.objects.filter(pk=self.dallas_event.pk).update(registration_status=Event.REG_OPEN)
        Division.objects.filter(pk=self.ddiv.pk).update(capacity=1)
        add_players(self.ddiv, 1, prefix='full')
        r = c.post(reverse('events:join', args=[self.dallas_event.slug]), {'division': self.ddiv.pk}, follow=True)
        self.assertFalse(Entry.objects.filter(division=self.ddiv, player1=self.player).exists())

    def test_wrong_codes_are_limited(self):
        c = Client()
        for i in range(20):
            c.get(reverse('events:invite', args=[f'NOPE{i:02d}']))
        self.assertEqual(Attempt.objects.filter(kind=Attempt.CODE).count(), 20)
        self.assertTrue(all(len(a) == 64 for a in Attempt.objects.values_list('address', flat=True)))   # hashed
        r = c.get(reverse('events:invite', args=[self.dallas_event.join_code]), follow=True)
        self.assertContains(r, 'Too many join codes')
        self.assertFalse(c.session.get('invited_events'))


# --------------------------------------------------------------- scenario 3: private events

class ScenarioPrivateEvent(TwoClubs):
    def test_private_event_is_never_listed(self):
        Event.objects.filter(pk=self.private.pk).update(status=Event.STATUS_LIVE, start_date=timezone.localdate())
        follower = make_user('fan')
        ClubFollow.objects.create(user=follower, club=self.dallas, is_home=True)
        for area in ('waco-tx', 'dallas-tx', 'all'):
            for user in (None, follower):
                c = self.browse(area, user)
                for url in (HOME, '/events/', self.dallas.get_absolute_url(), reverse('events:clubs') + '?q=dallas'):
                    self.assertNotContains(c.get(url), 'Dallas Members Night', msg_prefix=f'{area} {url}')
        self.assertEqual(Client().get(self.private.get_absolute_url()).status_code, 404)
        self.assertEqual(self.browse(user=follower).get(self.private.get_absolute_url()).status_code, 404)

    def test_registered_player_reopens_it_from_my_events_without_the_code(self):
        player = make_user('member')
        c = login(Client(), player)
        c.get(reverse('events:invite', args=[self.private.join_code]))
        c.post(reverse('events:join', args=[self.private.slug]), {'division': self.pdiv.pk})
        self.assertTrue(Entry.objects.filter(division=self.pdiv, player1=player).exists())
        c.logout()
        fresh = login(Client(), player)                                          # new session: no code in it
        self.assertFalse(fresh.session.get('invited_events'))
        mine = fresh.get(reverse('events:my_events'))
        self.assertContains(mine, 'Dallas Members Night')
        self.assertContains(mine, reverse('events:me', args=[self.private.slug]))
        for url in (self.private.get_absolute_url(), reverse('events:me', args=[self.private.slug]),
                    reverse('events:schedule', args=[self.private.slug])):
            self.assertEqual(fresh.get(url).status_code, 200, url)
        home = fresh.get(HOME)                                                      # in their My events, not in Discover
        listed = [card['event'].pk for group in home.context['open_groups'] for card in group['items']]
        self.assertNotIn(self.private.pk, listed)
        self.assertIn(self.private.pk, [row['event'].pk for row in home.context['mine']])

    def test_director_can_replace_a_leaked_code(self):
        c = login(Client(), self.dallas_director)
        old = self.private.join_code
        c.post(reverse('events:org_event_quick', args=[self.private.slug]), {'what': 'new_code'})
        new = Event.objects.get(pk=self.private.pk).join_code
        self.assertNotEqual(old, new)
        stranger = Client()
        stranger.get(reverse('events:invite', args=[old]))
        self.assertEqual(stranger.get(self.private.get_absolute_url()).status_code, 404)
        c.post(reverse('events:org_event_quick', args=[self.dallas_event.slug]), {'what': 'new_code'})
        self.assertEqual(Event.objects.get(pk=self.dallas_event.pk).join_code, self.dallas_event.join_code)  # public: kept


# --------------------------------------------------------------- scenario 4: club staff and schedule changes

def organize_urls(event):
    """Every organizer URL for one event, filled with that event's real objects."""
    div = event.divisions.first()
    entry = Entry.objects.filter(division__event=event).first()
    meeting = event.meetings.order_by('number').first()
    match = Match.objects.filter(event=event).first()
    values = {'slug': event.slug, 'division_id': div.pk, 'entry_id': entry.pk, 'number': meeting.number, 'match_id': match.pk}
    out = []
    for p in event_urls.urlpatterns:
        if isinstance(p, URLPattern) and p.name.startswith('org_') and '<slug:slug>' in str(p.pattern):
            names = p.pattern.regex.groupindex
            out.append(reverse(f'events:{p.name}', kwargs={k: values[k] for k in names}))
    return out


class ScenarioClubStaff(TwoClubs):
    def setUp(self):
        super().setUp()
        for event, div in ((self.waco_event, self.wdiv), (self.dallas_event, self.ddiv)):
            add_players(div, 4, prefix=f'p{event.pk}x')
            meeting = make_meeting(event, 1, courts=2, day=day(5))
            scheduling.generate_meeting(meeting)

    def counts(self):
        return (Event.objects.count(), Entry.objects.count(), Match.objects.count(), Meeting.objects.count(),
                list(Match.objects.order_by('pk').values_list('slot_index', 'court', 'status')),
                list(Event.objects.order_by('pk').values_list('name', 'status', 'registration_status', 'join_code')))

    def test_waco_director_cannot_open_or_post_any_dallas_organizer_url(self):
        urls = organize_urls(self.dallas_event)
        self.assertGreaterEqual(len(urls), 23)
        before = self.counts()
        c = login(Client(), self.waco_director)
        registration.register(self.waco_director, self.ddiv)                    # also a player in Dallas
        ClubFollow.objects.create(user=self.waco_director, club=self.dallas, is_home=True)
        before = self.counts()
        for url in urls:
            self.assertIn(c.get(url).status_code, (404, 405), url)
            self.assertEqual(c.post(url, {'what': 'registration', 'confirm': '1', 'court': 1, 'slot_index': 0,
                                          'email': 'x@test.example', 'role': 'coadmin', 'with': 1}).status_code, 404, url)
        self.assertEqual(self.counts(), before)
        self.assertEqual(c.get(self.dallas_event.get_absolute_url()).status_code, 200)   # can still view as a player
        dallas_ok = login(Client(), self.dallas_director)
        self.assertEqual(dallas_ok.get(reverse('events:org_event', args=[self.dallas_event.slug])).status_code, 200)

    def test_dallas_objects_cannot_be_reached_through_a_waco_url(self):
        c = login(Client(), self.waco_director)
        dallas_match = Match.objects.filter(event=self.dallas_event).first()
        dallas_entry = Entry.objects.filter(division=self.ddiv).first()
        before = self.counts()
        for url in (reverse('events:org_match_edit', args=[self.waco_event.slug, dallas_match.pk]),
                    reverse('events:org_match_swap', args=[self.waco_event.slug, dallas_match.pk]),
                    reverse('events:org_match_cancel', args=[self.waco_event.slug, dallas_match.pk]),
                    reverse('events:org_match_delete', args=[self.waco_event.slug, dallas_match.pk]),
                    reverse('events:org_withdraw', args=[self.waco_event.slug, dallas_entry.pk]),
                    reverse('events:org_division_edit', args=[self.waco_event.slug, self.ddiv.pk])):
            self.assertEqual(c.post(url, {'court': 1, 'slot_index': 0, 'with': dallas_match.pk}).status_code, 404, url)
        self.assertEqual(self.counts(), before)

    def test_events_can_only_be_created_for_your_own_club(self):
        c = login(Client(), self.waco_director)
        page = c.get(reverse('events:org_event_new'))
        self.assertContains(page, 'Waco Regional Tennis')
        self.assertNotContains(page, 'Dallas Pickleball Club')
        data = {'name': 'Sneaky Cup', 'kind': 'tournament', 'host_club': self.dallas.pk, 'venue': 'X', 'address': '',
                'city': self.dallas_city.pk, 'start_date': day(9), 'visibility': 'public', 'status': 'upcoming',
                'registration_status': 'open', 'ranking_basis': 'record', 'forfeit_points': 11}
        r = c.post(reverse('events:org_event_new'), data)
        self.assertContains(r, 'Select a valid choice')
        self.assertFalse(Event.objects.filter(name='Sneaky Cup').exists())
        c.post(reverse('events:org_event_new'), data | {'host_club': self.waco.pk, 'name': 'Fair Cup'})
        fair = Event.objects.get(name='Fair Cup')
        self.assertEqual((fair.host_club, fair.city, fair.director), (self.waco, self.dallas_city, self.waco_director))
        r = c.post(reverse('events:org_event_edit', args=[fair.slug]), data | {'name': 'Fair Cup', 'host_club': self.dallas.pk})
        self.assertEqual(Event.objects.get(pk=fair.pk).host_club, self.waco)   # cannot move to another club

    def test_dashboard_lists_only_the_clubs_own_events(self):
        organizer = make_user('wacoorg', organizer=True)
        theirs = make_event(organizer, name='Organizer Night', host_club=self.waco)
        page = login(Client(), self.waco_director).get(reverse('events:org_dashboard'))
        self.assertContains(page, 'Waco Open')
        self.assertContains(page, 'Organizer Night')                         # the club director runs every club event
        self.assertNotContains(page, 'Dallas Classic')
        self.assertNotContains(page, 'Dallas Members Night')
        self.assertTrue(can_manage(self.waco_director, theirs))

    def test_organizers_manage_only_their_own_or_assigned_events(self):
        a, b = make_user('orga', organizer=True), make_user('orgb', organizer=True)
        mine, other = make_event(a, name='A Night'), make_event(b, name='B Night')
        make_division(other)
        self.assertTrue(can_manage(a, mine))
        self.assertFalse(can_manage(a, other))
        self.assertEqual(login(Client(), a).get(reverse('events:org_event', args=[other.slug])).status_code, 404)
        from events.models import EventRole
        EventRole.objects.create(event=other, user=a, role=EventRole.COADMIN)        # assigned: now allowed
        self.assertTrue(can_manage(a, other))
        self.assertFalse(can_manage(a, self.waco_event))

    def test_club_director_decides_event_staff(self):
        organizer = make_user('wacoorg', organizer=True)
        theirs = make_event(organizer, name='Organizer Night', host_club=self.waco)
        helper = make_user('helper')
        c = login(Client(), self.waco_director)
        c.post(reverse('events:org_staff', args=[theirs.slug]), {'email': helper.email, 'role': 'scorekeeper'})
        self.assertTrue(theirs.roles.filter(user=helper).exists())

    def test_following_or_joining_never_grants_staff_rights(self):
        fan = make_user('fan')
        ClubFollow.objects.create(user=fan, club=self.waco, is_home=True)
        registration.register(fan, self.wdiv)
        self.assertFalse(is_organizer(fan))
        self.assertFalse(can_manage(fan, self.waco_event))
        self.assertEqual(login(Client(), fan).get(reverse('events:org_event', args=[self.waco_event.slug])).status_code, 404)

    def test_approving_an_organizer_makes_them_an_organizer_of_the_pilot_club(self):
        person = make_user('newbie')
        self.assertFalse(is_organizer(person))
        organizers.grant(person)
        self.assertEqual(ClubRole.objects.get(user=person).club, self.waco)
        self.assertEqual(ClubRole.objects.get(user=person).role, ClubRole.ORGANIZER)
        organizers.remove(person.pk)
        self.assertFalse(is_organizer(person))
        self.assertTrue(ClubRole.objects.filter(user=self.waco_director, role=ClubRole.DIRECTOR).exists())   # untouched


class ScenarioScheduleChange(TestCase):
    """A director moves a published match: court only, time only, both. Players see it and are told."""

    def setUp(self):
        self.director = make_user('wacodir')
        ClubRole.objects.create(club=Club.default(), user=self.director, role=ClubRole.DIRECTOR)
        self.organizer = make_user('wacoorg', organizer=True)
        self.event = make_event(self.organizer, name='Waco Week', kind='tournament', start_date=day(3))
        self.div = make_division(self.event, capacity=12)
        self.teams = add_teams(self.div, 4)
        self.week = make_meeting(self.event, 1, courts=4, day=day(3), end=time(22), matches_per_entry=1)
        self.a = add_match(self.week, self.div, self.teams[0], self.teams[1], 0, 1)
        self.b = add_match(self.week, self.div, self.teams[2], self.teams[3], 0, 2)
        self.c = login(Client(), self.director)              # the club director, not the event's own director
        from events.services import review
        digest = review.review(Meeting.objects.get(pk=self.week.pk))['digest']
        self.c.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'confirm': digest})
        self.assertEqual(Meeting.objects.get(pk=self.week.pk).status, Meeting.PUBLISHED)
        Alert.objects.all().delete()
        self.players = [self.teams[0].player1, self.teams[0].player2, self.teams[1].player1, self.teams[1].player2]
        self.others = [self.teams[2].player1, self.teams[3].player1]

    def move(self, **over):
        m = Match.objects.get(pk=self.a.pk)
        data = {'slot_index': m.slot_index, 'court': m.court, 'a1': m.a1_id, 'b1': m.b1_id, 'reschedule_note': ''} | over
        r = self.c.post(reverse('events:org_match_edit', args=[self.event.slug, m.pk]), data)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        return Match.objects.get(pk=m.pk)

    def check(self, match, text):
        when = self.week.slot_time(match.slot_index).strftime('%I:%M %p').lstrip('0')
        for user in self.players:
            alerts = list(Alert.objects.filter(user=user).values_list('kind', 'text'))
            self.assertEqual(len(alerts), 1, user)
            self.assertEqual(alerts[0][0], 'moved')
            self.assertIn(text, alerts[0][1])
            page = login(Client(), user).get(reverse('events:me', args=[self.event.slug]))
            self.assertContains(page, f'Court {match.court}')
            self.assertContains(page, when)
        for user in self.others:
            self.assertFalse(Alert.objects.filter(user=user).exists())
        Alert.objects.all().delete()

    def test_court_only(self):
        moved = self.move(court=3)
        self.assertEqual((moved.slot_index, moved.court), (0, 3))
        self.check(moved, 'Court 3')

    def test_time_only(self):
        moved = self.move(slot_index=2)
        self.assertEqual((moved.slot_index, moved.court), (2, 1))
        self.check(moved, self.week.slot_time(2).strftime('%I:%M %p').lstrip('0'))

    def test_court_and_time(self):
        moved = self.move(slot_index=1, court=4)
        self.assertEqual((moved.slot_index, moved.court), (1, 4))
        self.check(moved, 'Court 4')

    def test_the_director_picks_from_the_available_time_slots(self):
        page = self.c.get(reverse('events:org_match_edit', args=[self.event.slug, self.a.pk]))
        for s, t in enumerate(self.week.slot_times()):
            self.assertContains(page, f'<option value="{s}"', html=False)
        self.assertContains(page, '— Unscheduled —')


class SharedCourts(TestCase):
    """Two clubs at one facility: a court clash is found without revealing a private event."""

    def setUp(self):
        self.waco_city = City.pilot()
        self.waco = Club.default()
        self.other_club = make_club('Lake Shore Ladder', self.waco_city)
        self.dir_a, self.dir_b = make_user('dira'), make_user('dirb')
        venue = 'Waco Regional Tennis & Fitness Center'
        self.mine = make_event(self.dir_a, name='Waco Open', host_club=self.waco, venue=venue, city=self.waco_city)
        self.theirs = make_event(self.dir_b, name='Secret Ladder Night', host_club=self.other_club, venue=venue,
                                 city=self.waco_city, visibility=Event.VIS_PRIVATE)
        self.mdiv, self.tdiv = make_division(self.mine, capacity=4), make_division(self.theirs, capacity=4)
        a, b = add_teams(self.mdiv, 2, prefix='m')
        x, y = add_teams(self.tdiv, 2, prefix='t')
        self.week = make_meeting(self.mine, 1, courts=4, day=day(4))
        other = make_meeting(self.theirs, 1, courts=4, day=day(4))
        add_match(self.week, self.mdiv, a, b, 0, 2)
        add_match(other, self.tdiv, x, y, 0, 2)
        Meeting.objects.filter(pk=other.pk).update(status=Meeting.PUBLISHED)

    def court_warnings(self):
        return [c for c in scheduling.meeting_conflicts(self.week) if 'court' in c['detail']]

    def test_same_venue_same_city_other_club_warns_without_naming_it(self):
        found = self.court_warnings()
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]['hard'])
        self.assertIn('another event also uses court 2', found[0]['detail'])
        self.assertNotIn('Secret Ladder Night', str(found))

    def test_same_venue_name_in_another_city_is_not_the_same_courts(self):
        Event.objects.filter(pk=self.theirs.pk).update(city=make_city('Dallas'))
        self.assertEqual(self.court_warnings(), [])


# --------------------------------------------------------------- clubs, eligibility, data

class ClubPages(TwoClubs):
    def test_club_page_lists_what_it_hosts_wherever_it_is_played(self):
        away = make_event(self.waco_director, name='Waco Goes to Dallas', host_club=self.waco, venue='Reverchon Park',
                          city=self.dallas_city, start_date=day(8))
        guest = make_event(self.dallas_director, name='Dallas at Waco Regional', host_club=self.dallas,
                           venue='Waco Regional Tennis & Fitness Center', city=self.waco_city, start_date=day(9))
        draft = make_event(self.waco_director, name='Unannounced', host_club=self.waco, status=Event.STATUS_DRAFT)
        waco_page = Client().get(self.waco.get_absolute_url())
        self.assertContains(waco_page, 'Waco Open')
        self.assertContains(waco_page, 'Waco Goes to Dallas')
        self.assertNotContains(waco_page, 'Dallas at Waco Regional')    # shared facility, other club's event
        self.assertNotContains(waco_page, 'Unannounced')
        self.assertContains(Client().get(self.dallas.get_absolute_url()), 'Dallas at Waco Regional')

    def test_club_qr_opens_the_club_page(self):
        svg = Client().get(reverse('events:club_qr', args=[self.waco.slug]))
        self.assertEqual(svg['Content-Type'], 'image/svg+xml')
        expected = io.BytesIO()
        segno.make('http://testserver/c/waco-regional/', error='m').save(expected, kind='svg', scale=6, dark='#0f1f3d',
                                                                          light='#ffffff')
        self.assertEqual(svg.content, expected.getvalue())

    def test_search_by_name_or_city(self):
        self.assertContains(Client().get(reverse('events:clubs') + '?q=dallas'), 'Dallas Pickleball Club')
        page = Client().get(reverse('events:clubs') + '?q=regional')
        self.assertContains(page, 'Waco Regional Tennis')
        self.assertNotContains(page, 'Dallas Pickleball Club')

    def test_follow_home_and_unfollow(self):
        user = make_user('fan')
        c = login(Client(), user)
        url = lambda club: reverse('events:club_follow', args=[club.slug])
        c.post(url(self.waco), {'action': 'home'})
        c.post(url(self.dallas), {'action': 'home'})                            # only one home club
        self.assertEqual(list(ClubFollow.objects.filter(user=user, is_home=True).values_list('club', flat=True)), [self.dallas.pk])
        self.assertTrue(ClubFollow.objects.filter(user=user, club=self.waco).exists())
        c.post(url(self.waco), {'action': 'unfollow'})
        self.assertFalse(ClubFollow.objects.filter(user=user, club=self.waco).exists())
        self.assertEqual(c.get(url(self.waco)).status_code, 405)
        self.assertContains(Client().get(self.waco.get_absolute_url()), 'Log in to follow')


class Eligibility(TwoClubs):
    def setUp(self):
        super().setUp()
        self.mixed = make_division(self.waco_event, level='advanced', category='mixed', capacity=4,
                                   eligibility_note='One woman and one man, both rated 4.0 or higher')
        self.player, self.partner = make_user('ana'), make_user('ben')
        self.c = login(Client(), self.player)
        self.join = f'{reverse("events:join", args=[self.waco_event.slug])}?d={self.mixed.pk}'

    def test_rules_are_on_the_confirmation_screen_and_must_be_ticked(self):
        page = self.c.get(self.join)
        self.assertContains(page, 'One woman and one man, both rated 4.0 or higher')
        self.assertEqual(page.content.decode().count('name="confirm"'), 1)       # Join, tick, Confirm: 3 taps
        self.assertContains(page, 'I confirm our team meets these entry rules.')
        r = self.c.post(self.join, {'division': self.mixed.pk, 'partner': self.partner.email})
        self.assertContains(r, 'Tick the box to confirm')
        self.assertFalse(Entry.objects.filter(division=self.mixed).exists())

    def test_each_partner_confirms_separately(self):
        self.c.post(self.join, {'division': self.mixed.pk, 'partner': self.partner.email, 'confirm': 'on'})
        entry = Entry.objects.get(division=self.mixed)
        self.assertIsNotNone(entry.player1_confirmed_at)
        self.assertIsNone(entry.player2_confirmed_at)
        self.assertEqual(entry.partner_status, Entry.PENDING)
        p = login(Client(), self.partner)
        self.assertContains(p.get(reverse('events:my_events')), 'One woman and one man')
        r = p.post(reverse('events:partner_respond', args=[entry.pk]), {'answer': 'accept'}, follow=True)
        self.assertContains(r, 'Please confirm you meet the entry rules')
        self.assertEqual(Entry.objects.get(pk=entry.pk).partner_status, Entry.PENDING)
        p.post(reverse('events:partner_respond', args=[entry.pk]), {'answer': 'accept', 'confirm': 'on'})
        entry.refresh_from_db()
        self.assertEqual(entry.partner_status, Entry.CONFIRMED)
        self.assertIsNotNone(entry.player2_confirmed_at)
        self.assertGreaterEqual(entry.player2_confirmed_at, entry.player1_confirmed_at)

    def test_no_rules_no_box_and_no_timestamp(self):
        registration.register(self.player, self.wdiv)
        self.assertIsNone(Entry.objects.get(division=self.wdiv).player1_confirmed_at)

    def test_staff_and_earlier_registrations_have_no_timestamp_and_stay_valid(self):
        early = make_user('early')
        entry, _ = registration.register(early, self.wdiv)
        Division.objects.filter(pk=self.wdiv.pk).update(eligibility_note='Waco residents only')
        again, created = registration.register(early, Division.objects.get(pk=self.wdiv.pk))   # still registered
        self.assertEqual((again.pk, created, again.status), (entry.pk, False, Entry.ACTIVE))
        self.assertIsNone(again.player1_confirmed_at)
        staff_entry, _ = registration.register(make_user('walkin'), Division.objects.get(pk=self.wdiv.pk), by_staff=True)
        self.assertIsNone(staff_entry.player1_confirmed_at)
        with self.assertRaises(registration.RegistrationError):
            registration.register(make_user('late'), Division.objects.get(pk=self.wdiv.pk))

    def test_director_states_the_rules(self):
        c = login(Client(), self.waco_director)
        page = c.get(reverse('events:org_division_edit', args=[self.waco_event.slug, self.wdiv.pk]))
        self.assertContains(page, 'Who may enter (optional)')


class PilotMigration(TestCase):
    """0013 gives every event the Waco club, a city only when the address names it, and organizer roles."""

    def migrate(self):
        importlib.import_module('events.migrations.0013_pilot_club_waco').forward(apps, None)

    def test_existing_events_are_attached_without_other_changes(self):
        director = make_user('olddir')
        from users.models import Player
        Player.objects.filter(user=director).update(is_organizer=True)
        sure = make_event(director, name='Royal Rumble', address='900 Lake Shore Dr, Waco, TX 76708')
        unsure = make_event(director, name='Riverside Tuesday League', venue='Riverside Park Courts', address='400 Riverside Dr')
        lookalike = make_event(director, name='Elsewhere', address='5 Elm St, West Waco, TX')
        div = make_division(sure, fmt=Division.SCRAMBLE)
        entry, _ = registration.register(make_user('kept'), div)
        Event.objects.update(city=None)
        before = list(Event.objects.order_by('pk').values_list('slug', 'join_code', 'venue', 'address', 'host_club'))
        self.migrate()
        self.migrate()                                                          # running twice changes nothing more
        after = {e.pk: e for e in Event.objects.select_related('city', 'host_club')}
        self.assertEqual(after[sure.pk].city.slug, 'waco-tx')
        self.assertIsNone(after[unsure.pk].city)
        self.assertIsNone(after[lookalike.pk].city)
        self.assertEqual(list(Event.objects.order_by('pk').values_list('slug', 'join_code', 'venue', 'address', 'host_club')), before)
        self.assertTrue(all(e.host_club.slug == 'waco-regional' for e in after.values()))
        self.assertEqual(list(ClubRole.objects.filter(user=director).values_list('role', flat=True)), ['organizer'])
        self.assertTrue(Entry.objects.filter(pk=entry.pk, status=Entry.ACTIVE, player1_confirmed_at=None).exists())

    def test_report_flags_cities_for_review_and_sets_them(self):
        e = make_event(make_user('d'), name='Riverside Tuesday League', venue='Riverside Park Courts')
        Event.objects.filter(pk=e.pk).update(city=None)
        out = io.StringIO()
        call_command('club_report', stdout=out)
        self.assertIn('REVIEW: no venue city', out.getvalue())
        call_command('club_report', '--set-city', e.slug, 'waco-tx', stdout=io.StringIO())
        self.assertEqual(Event.objects.get(pk=e.pk).city.slug, 'waco-tx')

    def test_club_role_command(self):
        u = make_user('boss')
        call_command('club_role', 'waco-regional', u.email, 'director', stdout=io.StringIO())
        self.assertEqual(ClubRole.objects.get(user=u).role, ClubRole.DIRECTOR)
        call_command('club_role', 'waco-regional', u.email, 'remove', stdout=io.StringIO())
        self.assertFalse(ClubRole.objects.filter(user=u).exists())

    def test_address_naming_a_city_sets_it_only_for_new_events(self):
        e = make_event(make_user('d'), name='New', address='900 Lake Shore Dr, Waco, TX 76708', city=None)
        self.assertEqual(e.city.slug, 'waco-tx')
        Event.objects.filter(pk=e.pk).update(city=None)
        e.refresh_from_db()
        e.save()
        self.assertIsNone(Event.objects.get(pk=e.pk).city)                     # a reviewed blank stays blank
