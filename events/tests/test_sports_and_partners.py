"""Sport picker, partner acceptance, and the score page's return link."""
from django.test import TestCase
from django.urls import reverse

from events.models import Division, Entry, Event, MatchLineup, Sport
from events.services import partners, registration, roster, scheduling
from .factories import PASSWORD, add_teams, make_division, make_event, make_meeting, make_user


class SportPickerTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.pickleball = Sport.objects.get(slug='pickleball')
        self.other = Sport.objects.create(name='Tennis', slug='tennis')
        self.p_event = make_event(self.director, name='Pickle Open')
        make_division(self.p_event, fmt=Division.SCRAMBLE)
        self.t_event = make_event(self.director, name='Tennis Open', sport=self.other)
        make_division(self.t_event, fmt=Division.SCRAMBLE)

    def test_first_visit_asks_for_a_sport(self):
        page = self.client.get('/')
        self.assertContains(page, 'Choose your sport')
        self.assertContains(page, reverse('events:sport_home', args=['pickleball']))
        self.assertNotContains(page, 'Pickle Open')

    def test_sport_home_shows_only_that_sport_and_is_remembered(self):
        home = reverse('events:sport_home', args=['pickleball'])
        page = self.client.get(home)
        self.assertContains(page, 'Pickle Open')
        self.assertNotContains(page, 'Tennis Open')
        self.assertContains(page, reverse('events:sports'))          # way back to all sports
        self.assertRedirects(self.client.get('/'), home)             # returning visitors skip the picker
        events = self.client.get('/events/')
        self.assertContains(events, 'Pickle Open')
        self.assertNotContains(events, 'Tennis Open')

    def test_switching_sports(self):
        self.client.get(reverse('events:sport_home', args=['pickleball']))
        self.assertContains(self.client.get(reverse('events:sports')), 'Choose your sport')
        self.client.get(reverse('events:sport_home', args=['tennis']))
        self.assertRedirects(self.client.get('/'), reverse('events:sport_home', args=['tennis']))
        self.assertContains(self.client.get('/events/'), 'Tennis Open')

    def test_choice_survives_logout(self):
        self.client.post(reverse('users:login'), {'username': 'director@test.example', 'password': PASSWORD})
        self.client.get(reverse('events:sport_home', args=['tennis']))
        page = self.client.post(reverse('users:logout'), follow=True)
        self.assertContains(page, 'Tennis Open')

    def test_events_page_without_a_choice_goes_to_the_picker_when_there_are_several(self):
        self.assertRedirects(self.client.get('/events/'), reverse('events:sports'))
        self.other.is_active = False
        self.other.save()
        self.assertContains(self.client.get('/events/'), 'Pickle Open')

    def test_hidden_or_unknown_sport(self):
        self.client.get(reverse('events:sport_home', args=['tennis']))
        self.other.is_active = False
        self.other.save()
        self.assertContains(self.client.get('/'), 'Choose your sport')
        for slug in ('tennis', 'nope'):
            self.assertEqual(self.client.get(reverse('events:sport_home', args=[slug])).status_code, 404)

    def test_event_page_shows_its_own_sport(self):
        self.client.get(reverse('events:sport_home', args=['pickleball']))
        self.assertEqual(self.client.get(self.t_event.get_absolute_url()).context['current_sport'], self.other)

    def test_new_event_defaults_and_form_offers_choice_only_when_needed(self):
        self.assertEqual(self.p_event.sport, self.pickleball)
        self.client.force_login(self.director)
        self.assertIn('sport', self.client.get(reverse('events:org_event_new')).context['form'].fields)
        self.other.is_active = False
        self.other.save()
        self.assertNotIn('sport', self.client.get(reverse('events:org_event_new')).context['form'].fields)
        # Editing an event in a hidden sport must not move it.
        self.assertEqual(self.client.get(reverse('events:org_event_edit', args=[self.t_event.slug]))
                         .context['form'].initial['sport'], self.other.pk)


class PartnerAcceptTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, capacity=4)
        self.pat, self.avery = make_user('pat', 'Pat'), make_user('avery', 'Avery')
        self.entry, _ = registration.register(self.pat, self.div, partner=self.avery.email)

    def as_user(self, user):
        c = self.client_class()
        c.force_login(user)
        return c

    def answer(self, user, value, entry=None):
        return self.as_user(user).post(reverse('events:partner_respond', args=[(entry or self.entry).pk]), {'answer': value})

    def reload(self):
        return Entry.objects.get(pk=self.entry.pk)

    def test_pending_holds_the_spot_but_hides_the_invited_player(self):
        self.assertEqual(self.entry.partner_status, Entry.PENDING)
        self.assertEqual(self.div.spots_remaining, 3)
        self.assertEqual(self.entry.name, 'Pat & partner pending')
        self.assertNotContains(self.client.get(reverse('events:standings', args=[self.event.slug])), 'Avery')
        self.assertContains(self.as_user(self.pat).get(reverse('events:me', args=[self.event.slug])), 'Waiting for Avery')
        self.assertContains(self.as_user(self.director).get(reverse('events:org_roster', args=[self.event.slug])), 'Waiting for Avery')

    def test_invited_player_sees_request_everywhere_they_would_look(self):
        c = self.as_user(self.avery)
        for url in (reverse('events:sport_home', args=['pickleball']), reverse('events:my_events'), self.event.get_absolute_url()):
            self.assertContains(c.get(url), 'Pat wants you as a doubles partner')
        self.assertNotContains(self.as_user(make_user('x')).get(reverse('events:my_events')), 'wants you as a')

    def test_accept(self):
        self.answer(self.avery, 'accept')
        e = self.reload()
        self.assertEqual((e.partner_status, e.name), (Entry.CONFIRMED, 'Pat & Avery'))
        self.assertContains(self.as_user(self.avery).get(reverse('events:my_events')), self.event.name)

    def test_decline_then_choose_another_partner(self):
        self.answer(self.avery, 'decline')
        e = self.reload()
        self.assertEqual((e.player2, e.partner_status, e.name), (None, Entry.NEEDED, 'Pat & partner needed'))
        self.assertEqual(self.div.spots_remaining, 3)
        c = self.as_user(self.pat)
        url = reverse('events:partner_change', args=[e.pk])
        c.post(url, {'partner': 'pat@test.example'})
        c.post(url, {'partner': 'nobody@nowhere.test'})
        self.assertEqual(self.reload().partner_status, Entry.NEEDED)
        c.post(url, {'partner': 'Guest Gale'})
        self.assertEqual((self.reload().partner_status, self.reload().name), (Entry.CONFIRMED, 'Pat & Guest Gale'))

    def test_only_the_invited_player_can_answer_and_only_once(self):
        for user in (self.pat, self.director, make_user('stranger')):
            self.answer(user, 'accept')
            self.assertEqual(self.reload().partner_status, Entry.PENDING)
        self.assertEqual(self.client.post(reverse('events:partner_respond', args=[self.entry.pk]), {'answer': 'accept'}).status_code, 302)
        self.assertEqual(self.as_user(self.avery).get(reverse('events:partner_respond', args=[self.entry.pk])).status_code, 405)
        self.answer(self.avery, 'accept')
        self.answer(self.avery, 'decline')
        self.assertEqual(self.reload().partner_status, Entry.CONFIRMED)

    def test_only_the_registrant_can_change_partner_and_not_after_confirmation(self):
        with self.assertRaises(partners.PartnerError):
            partners.change_partner(self.avery, self.entry.pk, 'Someone')
        partners.respond(self.avery, self.entry.pk, True)
        with self.assertRaises(partners.PartnerError):
            partners.change_partner(self.pat, self.entry.pk, 'Someone')

    def test_pending_request_never_blocks_the_invited_player(self):
        e, created = registration.register(self.avery, self.div, partner='Other Friend')
        self.assertTrue(created)
        self.assertEqual(self.reload().partner_status, Entry.NEEDED)     # their own sign-up answers the request
        with self.assertRaises(partners.PartnerError):
            partners.respond(self.avery, self.entry.pk, True)

    def test_accepting_one_request_releases_the_others(self):
        rival = make_user('rival', 'Rival')
        second, _ = registration.register(rival, self.div, partner=self.avery.email)
        partners.respond(self.avery, second.pk, True)
        self.assertEqual(self.reload().partner_status, Entry.NEEDED)
        self.assertEqual(Entry.objects.filter(division=self.div, player2=self.avery).count(), 1)

    def test_schedule_lists_partner_only_after_acceptance(self):
        add_teams(self.div, 1)
        w = make_meeting(self.event, 1, matches_per_entry=1)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.assertFalse(MatchLineup.objects.filter(user=self.avery).exists())
        self.assertNotContains(self.client.get(reverse('events:schedule', args=[self.event.slug])), 'Avery')
        partners.respond(self.avery, self.entry.pk, True)
        self.assertTrue(MatchLineup.objects.filter(match=w.matches.get(), user=self.avery).exists())

    def test_director_added_teams_and_substitutes_are_confirmed(self):
        a, b, sub = make_user('a1', 'A1'), make_user('b1', 'B1'), make_user('sub', 'Sub')
        e, _ = registration.register(a, self.div, partner=b.email, by_staff=True)
        self.assertEqual(e.partner_status, Entry.CONFIRMED)
        roster.substitute(self.entry, 'player2', sub.email, self.director)
        self.assertEqual((self.reload().partner_status, self.reload().name), (Entry.CONFIRMED, 'Pat & Sub'))
        # Promoting an invited player to the registrant's place never pairs them with themselves.
        other, _ = registration.register(make_user('c1'), self.div, partner=self.avery.email)
        roster.substitute(other, 'player1', self.avery.email, self.director)
        other.refresh_from_db()
        self.assertEqual((other.player1, other.player2, other.partner_status), (self.avery, None, Entry.NEEDED))


class ReturnLinkAndPrivateAccessTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, status=Event.STATUS_LIVE, visibility=Event.VIS_PRIVATE)
        self.div = make_division(self.event, capacity=2)
        self.teams = add_teams(self.div, 2)
        w = make_meeting(self.event, 1, matches_per_entry=1)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.match = w.matches.get()

    def test_score_page_never_links_or_redirects_to_another_site(self):
        self.client.force_login(self.director)
        url = reverse('events:match_score', args=[self.match.pk])
        for bad in ('//evil.test/', 'https://evil.test/', '/\\evil.test', 'javascript:alert(1)'):
            self.assertEqual(self.client.get(url, {'next': bad}).context['next'], self.event.get_absolute_url(), bad)
            resp = self.client.post(url, {'score_a': 11, 'score_b': 4, 'next': bad})
            self.assertEqual(resp['Location'], self.event.get_absolute_url(), bad)
        ok = reverse('events:schedule', args=[self.event.slug])
        self.assertEqual(self.client.post(url, {'score_a': 11, 'score_b': 4, 'next': ok})['Location'], ok)

    def test_withdrawn_player_keeps_access_to_past_results_of_a_private_event(self):
        roster.withdraw(self.teams[0], self.director)
        self.client.force_login(self.teams[0].player1)
        self.assertEqual(self.client.get(reverse('events:standings', args=[self.event.slug])).status_code, 200)


class HomeOrderAndDirectionsTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)

    def test_open_registration_comes_before_live(self):
        make_event(self.director, name='Live League', status=Event.STATUS_LIVE, registration_status=Event.REG_CLOSED)
        joined = make_event(self.director, name='Joined Already', registration_status=Event.REG_CLOSED)
        player = make_user('joined')
        registration.register(player, make_division(joined, fmt=Division.SCRAMBLE), by_staff=True)
        make_event(self.director, name='Open Night')
        self.client.force_login(player)
        html = self.client.get('/sports/pickleball/').content.decode()
        self.assertLess(html.index('Open Night'), html.index('Joined Already'))
        self.assertLess(html.index('Joined Already'), html.index('Live League'))
        self.assertLess(html.index('Open for registration'), html.index('Live now'))
        self.assertLess(html.index('Open Night'), html.index('Live League'))

    def test_about_links_to_map_apps_with_the_address(self):
        event = make_event(self.director, venue='Campus Courts', address='209 Speight Ave, Waco, TX 76706 & "gate"')
        page = self.client.get(event.get_absolute_url())
        q = '209%20Speight%20Ave%2C%20Waco%2C%20TX%2076706%20%26%20%22gate%22'
        for link in (f'https://www.google.com/maps/search/?api=1&amp;query={q}', f'https://maps.apple.com/?q={q}',
                     f'https://waze.com/ul?q={q}&amp;navigate=yes'):
            self.assertContains(page, link)
        self.assertContains(page, 'rel="noopener noreferrer"', count=3)   # the event link is not passed on

    def test_directions_use_the_venue_when_there_is_no_address(self):
        event = make_event(self.director, venue='Riverside Park Courts')
        self.assertContains(self.client.get(event.get_absolute_url()), 'maps.apple.com/?q=Riverside%20Park%20Courts')
