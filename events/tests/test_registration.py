"""Joining events: invitations, duplicates, the last spot, private access."""
import threading

from django.db import connections
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from events.models import Division, Entry, Event
from events.services import partners, registration
from .factories import add_players, make_division, make_event, make_user


class JoinFlowTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, name='Open Night')
        self.beginner = make_division(self.event, level='beginner', capacity=4, fmt=Division.SCRAMBLE)
        self.inter = make_division(self.event, level='intermediate', capacity=4, fmt=Division.SCRAMBLE)
        self.player = make_user('pat', 'Pat')

    def test_returning_player_joins_correct_division_from_invitation(self):
        self.client.force_login(self.player)
        invite = reverse('events:invite', args=[self.event.join_code]) + f'?d={self.inter.pk}'
        resp = self.client.get(invite)
        confirm_url = reverse('events:join', args=[self.event.slug]) + f'?d={self.inter.pk}'
        self.assertRedirects(resp, confirm_url)
        page = self.client.get(confirm_url)
        self.assertContains(page, self.inter.name)
        self.assertContains(page, '>Confirm<')
        # Tap 2: confirm
        resp = self.client.post(confirm_url, {'division': self.inter.pk})
        self.assertRedirects(resp, reverse('events:me', args=[self.event.slug]))
        entry = Entry.objects.get(player1=self.player)
        self.assertEqual(entry.division, self.inter)
        me = self.client.get(reverse('events:me', args=[self.event.slug]))
        self.assertContains(me, 'not published yet')

    def test_signed_out_player_returns_to_same_registration(self):
        url = reverse('events:join', args=[self.event.slug]) + f'?d={self.inter.pk}'
        resp = self.client.get(url)
        login = reverse('users:login')
        self.assertTrue(resp['Location'].startswith(login))
        self.assertIn('next=', resp['Location'])
        resp = self.client.post(login, {'username': 'pat@test.example', 'password': 'test-pass-123!', 'next': url})
        self.assertRedirects(resp, url)

    def test_duplicate_submissions_do_not_duplicate(self):
        self.client.force_login(self.player)
        url = reverse('events:join', args=[self.event.slug])
        for _ in range(3):
            self.client.post(url + f'?d={self.inter.pk}', {'division': self.inter.pk})
        self.assertEqual(Entry.objects.filter(player1=self.player).count(), 1)
        self.assertEqual(self.inter.spots_remaining, 3)

    def test_fixed_doubles_needs_partner_and_shows_team_spots(self):
        fixed = make_division(self.event, level='advanced', category='mens', capacity=3)
        self.client.force_login(self.player)
        url = reverse('events:join', args=[self.event.slug]) + f'?d={fixed.pk}'
        page = self.client.get(url)
        self.assertContains(page, 'Partner')
        self.assertContains(page, '3 of 3 team spots left')
        resp = self.client.post(url, {'division': fixed.pk, 'partner': ''})
        self.assertEqual(Entry.objects.filter(division=fixed).count(), 0)
        partner = make_user('kim', 'Kim')
        self.client.post(url, {'division': fixed.pk, 'partner': 'kim@test.example'})
        e = Entry.objects.get(division=fixed)
        self.assertEqual(e.player2, partner)
        self.assertEqual(fixed.spots_label, '2 of 3 team spots left')
        self.assertEqual(self.beginner.spots_label, '4 of 4 player spots left')
        # Once they accept, the partner cannot be registered again with someone else.
        partners.respond(partner, e.pk, True)
        with self.assertRaises(registration.RegistrationError):
            registration.register(make_user('lee'), fixed, partner='kim@test.example')

    def test_spots_left_shown_wherever_a_player_can_join(self):
        add_players(self.beginner, 3)
        add_players(self.inter, 1, prefix='i')
        self.client.force_login(self.player)
        join = reverse('events:join', args=[self.event.slug])
        for url in ('/sports/pickleball/', self.event.get_absolute_url(), join):
            page = self.client.get(url)
            self.assertContains(page, '1 of 4 player spots left')
            self.assertContains(page, '3 of 4 player spots left')
        self.assertContains(self.client.get(f'{join}?d={self.beginner.pk}'), '1 of 4 player spots left')
        registration.register(make_user('last'), self.beginner)       # someone else takes it
        self.assertNotContains(self.client.get('/sports/pickleball/'), '1 of 4')
        self.assertContains(self.client.get('/sports/pickleball/'), 'Full')

    def test_closed_registration_shows_who_joined_instead_of_spots(self):
        add_players(self.beginner, 3)
        self.event.registration_status = Event.REG_CLOSED
        self.event.save()
        page = self.client.get(self.event.get_absolute_url())
        self.assertContains(page, '3 players joined')
        self.assertNotContains(page, 'spots left')

    def test_last_spot_cannot_be_claimed_twice(self):
        add_players(self.beginner, 3)
        a, b = make_user('a1'), make_user('b1')
        entry, created = registration.register(a, self.beginner)
        self.assertTrue(created)
        with self.assertRaises(registration.DivisionFull):
            registration.register(b, self.beginner)
        self.assertEqual(self.beginner.active_entries().count(), 4)

    def test_database_constraint_blocks_overbooking(self):
        from django.db import IntegrityError, transaction
        e, _ = registration.register(make_user('x1'), self.beginner)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Entry.objects.create(division=self.beginner, player1=make_user('x2'), spot=e.spot)

    def test_registration_closed_but_event_still_followable(self):
        self.event.registration_status = Event.REG_CLOSED
        self.event.status = Event.STATUS_LIVE
        self.event.save()
        with self.assertRaises(registration.RegistrationError):
            registration.register(self.player, self.inter)
        resp = self.client.get(self.event.get_absolute_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Registration closed')
        home = self.client.get('/sports/pickleball/')
        self.assertContains(home, 'Open Night')   # in Live now


class PrivateEventTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, name='Secret Club', visibility=Event.VIS_PRIVATE)
        self.div = make_division(self.event, fmt=Division.SCRAMBLE)

    def test_direct_link_hidden_without_invite(self):
        for url in (self.event.get_absolute_url(), reverse('events:schedule', args=[self.event.slug]),
                    reverse('events:standings', args=[self.event.slug])):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get('/sports/pickleball/'), 'Secret Club')
        self.assertNotContains(self.client.get('/events/'), 'Secret Club')
        stranger = make_user('stranger')
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse('events:join', args=[self.event.slug])).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:org_event', args=[self.event.slug])).status_code, 404)

    def test_invite_code_grants_access(self):
        self.client.get(reverse('events:invite', args=[self.event.join_code.lower()]))
        self.assertEqual(self.client.get(self.event.get_absolute_url()).status_code, 200)
        qr = self.client.get(reverse('events:qr', args=[self.event.slug]))
        self.assertEqual(qr['Content-Type'], 'image/svg+xml')
        # Without the namespace a browser shows a broken image.
        self.assertIn(b'xmlns="http://www.w3.org/2000/svg"', qr.content)


class ConcurrentLastSpotTests(TransactionTestCase):
    """Two real connections race for the final spot; exactly one wins."""

    def test_two_users_race_for_final_spot(self):
        director = make_user('director', organizer=True)
        event = make_event(director)
        div = make_division(event, fmt=Division.SCRAMBLE, capacity=2)
        add_players(div, 1)
        racers = [make_user('r1'), make_user('r2')]
        barrier = threading.Barrier(2)
        results = []

        def attempt(user):
            try:
                barrier.wait()
                _, created = registration.register(user, Division.objects.get(pk=div.pk))
                results.append('ok' if created else 'dup')
            except registration.DivisionFull:
                results.append('full')
            except Exception as exc:  # pragma: no cover - surfaced in assertion
                results.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=attempt, args=(u,)) for u in racers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ['full', 'ok'])
        self.assertEqual(div.active_entries().count(), 2)
