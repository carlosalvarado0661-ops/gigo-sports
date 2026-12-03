"""Becoming an organizer without Django Admin, and a demo reset that spares real data."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import City, Club, Division, Event
from events.permissions import is_organizer
from events.services import organizers, registration, scheduling, scoring
from users.models import OrganizerRequest
from .factories import PASSWORD, add_teams, make_division, make_event, make_meeting, make_user

User = get_user_model()
DETAILS = {'organization': 'Oak Courts Club', 'location': 'Waco, TX', 'note': 'Six outdoor courts.'}


class OrganizerAccessTests(TestCase):
    def setUp(self):
        self.user = make_user('newclub', 'Nia Cole')
        self.admin = make_user('boss')
        User.objects.filter(pk=self.admin.pk).update(is_superuser=True)
        self.start, self.review = reverse('events:org_start'), reverse('events:org_requests')

    def as_(self, user):
        self.client.login(username=user.username, password=PASSWORD)

    def ask(self, **over):
        self.as_(self.user)
        return self.client.post(self.start, DETAILS | over, follow=True)

    def allowed(self, user=None):
        return is_organizer(User.objects.get(pk=(user or self.user).pk))

    def decide(self, action, **extra):
        return self.client.post(self.review, {'action': action, **extra}, follow=True)

    def test_whole_journey_without_django_admin(self):
        self.assertContains(self.ask(), 'waiting for approval')
        self.assertFalse(self.allowed())
        self.assertEqual(self.client.get(reverse('events:org_event_new')).status_code, 403)
        self.as_(self.admin)
        self.assertContains(self.client.get(reverse('events:org_dashboard')), 'Organizers (1 new)')
        self.assertContains(self.client.get(self.review), 'Oak Courts Club')
        self.decide('approve', request=OrganizerRequest.objects.get().pk)
        self.assertTrue(self.allowed())
        self.as_(self.user)
        self.assertContains(self.client.get(reverse('events:org_dashboard')), 'Create your first event')
        self.client.post(reverse('events:org_event_new'), {
            'name': 'Oak Opener', 'kind': 'league', 'host_club': Club.default().pk, 'venue': 'Oak Courts', 'address': '',
            'city': City.pilot().pk, 'description': '',
            'start_date': timezone.localdate() + timedelta(days=9), 'visibility': 'public', 'status': 'upcoming',
            'registration_status': 'open', 'ranking_basis': Event._meta.get_field('ranking_basis').default,
            'forfeit_points': Event._meta.get_field('forfeit_points').default})
        self.assertEqual(Event.objects.get(name='Oak Opener').director, self.user)

    def test_asking_never_grants_access(self):
        self.ask(is_organizer='on', status='approved', user=self.admin.pk)
        r = OrganizerRequest.objects.get()
        self.assertEqual((r.user, r.status), (self.user, OrganizerRequest.PENDING))
        self.assertFalse(self.allowed())

    def test_only_site_admins_review(self):
        self.ask()
        req = OrganizerRequest.objects.get()
        organizer = make_user('other', organizer=True)
        for u in (self.user, organizer):
            self.as_(u)
            self.assertEqual(self.client.get(self.review).status_code, 404)
            for action in ('approve', 'add', 'remove'):
                r = self.client.post(self.review, {'action': action, 'request': req.pk, 'email': self.user.email,
                                                   'user': organizer.pk})
                self.assertEqual(r.status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(self.review, {'action': 'approve', 'request': req.pk}).status_code, 302)
        self.assertFalse(self.allowed())
        self.assertTrue(self.allowed(organizer))

    def test_signed_out_visitor_is_sent_to_log_in_and_back(self):
        self.assertRedirects(self.client.get(self.start), f"{reverse('users:login')}?next={self.start}")

    def test_decline_then_ask_again(self):
        self.ask()
        self.as_(self.admin)
        self.decide('decline', request=OrganizerRequest.objects.get().pk)
        self.assertFalse(self.allowed())
        self.as_(self.user)
        self.assertContains(self.client.get(self.start), 'not approved')
        self.ask(note='More details')
        r = OrganizerRequest.objects.get()
        self.assertEqual((r.status, r.note, r.decided_by), (OrganizerRequest.PENDING, 'More details', None))

    def test_a_decision_cannot_be_made_twice(self):
        self.ask()
        req = OrganizerRequest.objects.get()
        organizers.decide(self.admin, req.pk, approve=False)
        with self.assertRaises(organizers.OrganizerError):
            organizers.decide(self.admin, req.pk, approve=True)
        self.assertFalse(self.allowed())

    def test_pending_request_can_be_corrected_not_duplicated(self):
        self.ask()
        self.ask(organization='Oak Courts and Friends')
        self.assertEqual(OrganizerRequest.objects.get().organization, 'Oak Courts and Friends')

    def test_required_details(self):
        self.ask(organization=' ', location='')
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_admin_adds_by_email_and_removes_without_touching_events(self):
        self.as_(self.admin)
        self.decide('add', email=self.user.email.upper())
        self.assertTrue(self.allowed())
        event = make_event(User.objects.get(pk=self.user.pk))
        self.decide('remove', user=self.user.pk)
        self.assertFalse(self.allowed())
        self.as_(self.user)
        self.assertEqual(self.client.get(reverse('events:org_event', args=[event.slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse('events:org_event_new')).status_code, 403)

    def test_adding_an_unknown_email_explains(self):
        self.as_(self.admin)
        self.assertContains(self.decide('add', email='nobody@test.example'), 'sign up first')

    def test_removed_organizer_can_ask_again(self):
        self.ask()
        organizers.decide(self.admin, OrganizerRequest.objects.get().pk, approve=True)
        organizers.remove(self.user.pk)
        self.assertContains(self.ask(), 'waiting for approval')

    def test_organizers_skip_the_request_form(self):
        self.as_(make_user('already', organizer=True))
        self.assertRedirects(self.client.get(self.start), reverse('events:org_dashboard'))

    def test_bad_ids_are_harmless(self):
        self.as_(self.admin)
        for post in ({'request': 'x'}, {'request': '999'}, {}):
            self.assertEqual(self.decide('approve', **post).status_code, 200)
        for post in ({'user': 'x'}, {'user': '999'}):
            self.assertEqual(self.decide('remove', **post).status_code, 200)

    def test_one_organizer_cannot_open_another_ones_event(self):
        event = make_event(make_user('rival', organizer=True))
        self.as_(make_user('mine', organizer=True))
        for name in ('org_event', 'org_roster', 'org_staff', 'org_event_edit'):
            self.assertEqual(self.client.get(reverse(f'events:{name}', args=[event.slug])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('events:org_dashboard')), event.name)

    def test_event_names_cannot_hide_organizer_pages(self):
        self.as_(self.admin)
        for name in ('New', 'Start', 'Requests'):
            event = make_event(self.admin, name=name)
            self.assertContains(self.client.get(reverse('events:org_event', args=[event.slug])), 'Player scoring')

    def test_profile_offers_it_only_to_non_organizers(self):
        self.as_(self.user)
        self.assertContains(self.client.get(reverse('users:profile')), self.start)
        self.as_(make_user('already', organizer=True))
        self.assertNotContains(self.client.get(reverse('users:profile')), self.start)


class OrganizerSignupTests(TestCase):
    URL = reverse('users:register')
    PERSON = {'first_name': 'Nia', 'last_name': 'Cole', 'email': 'nia@test.example',
              'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951'}
    COURTS = {'org-organization': 'Oak Courts Club', 'org-location': 'Waco, TX', 'org-note': ''}

    def sign_up(self, role='organizer', query='', **over):
        return self.client.post(self.URL + query, self.PERSON | self.COURTS | {'role': role} | over, follow=True)

    def user(self):
        return User.objects.filter(email='nia@test.example').first()

    def checked(self, response):
        html = response.content.decode()
        return [v for v in ('player', 'organizer') if f'value="{v}" checked' in html]

    def test_signing_up_as_organizer_waits_for_approval(self):
        r = self.sign_up()
        self.assertContains(r, 'waiting for approval')
        self.assertContains(r, 'Oak Courts Club')
        req = OrganizerRequest.objects.get()
        self.assertEqual((req.user, req.status, req.location), (self.user(), OrganizerRequest.PENDING, 'Waco, TX'))
        self.assertFalse(is_organizer(self.user()))
        self.assertEqual(self.client.get(reverse('events:org_event_new')).status_code, 403)

    def test_approval_then_opens_the_organize_pages(self):
        self.sign_up()
        organizers.decide(make_user('boss'), OrganizerRequest.objects.get().pk, approve=True)
        self.assertEqual(self.client.get(reverse('events:org_event_new')).status_code, 200)

    def test_posting_extra_fields_never_grants_access(self):
        self.sign_up(is_organizer='on', is_superuser='on', is_staff='on', status='approved', **{'org-status': 'approved'})
        u = self.user()
        self.assertFalse(is_organizer(u) or u.is_staff or u.is_superuser)
        self.assertEqual(OrganizerRequest.objects.get().status, OrganizerRequest.PENDING)

    def test_player_signup_makes_no_request_even_with_court_details(self):
        r = self.sign_up('player')
        self.assertContains(r, 'player account is ready')
        self.assertIsNotNone(self.user())
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_signup_without_a_choice_is_a_player(self):
        self.client.post(self.URL, self.PERSON)
        self.assertIsNotNone(self.user())
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_unknown_choice_is_a_player(self):
        self.sign_up('admin')
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_organizer_needs_club_and_location_and_no_half_account_is_left(self):
        r = self.sign_up(**{'org-organization': ' ', 'org-location': ''})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'This field is required', 2)
        self.assertIsNone(self.user())
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_mistake_keeps_the_choice_and_what_was_typed(self):
        r = self.sign_up(password2='different-951')
        self.assertIsNone(self.user())
        self.assertFalse(OrganizerRequest.objects.exists())
        self.assertEqual(self.checked(r), ['organizer'])
        self.assertContains(r, 'value="Oak Courts Club"')

    def test_page_starts_on_player_and_the_organizer_link_preselects(self):
        self.assertEqual(self.checked(self.client.get(self.URL)), ['player'])
        self.assertEqual(self.checked(self.client.get(self.URL + '?as=organizer')), ['organizer'])
        self.assertEqual(self.checked(self.client.get(self.URL + '?next=' + reverse('events:org_start'))), ['organizer'])

    def test_choosing_player_on_the_organizer_link_is_respected(self):
        self.sign_up('player', '?as=organizer')
        self.assertFalse(OrganizerRequest.objects.exists())

    def test_hidden_organizer_fields_do_not_block_the_browser(self):
        html = self.client.get(self.URL).content.decode()
        for name in ('org-organization', 'org-location'):
            tag = html[html.index(f'name="{name}"'):].split('>')[0]
            self.assertNotIn('required', tag)

    def test_invitation_still_returns_to_the_event(self):
        event = make_event(make_user('director', organizer=True))
        make_division(event)
        url = reverse('events:join', args=[event.slug])
        r = self.sign_up(next=url)
        self.assertEqual(r.request['PATH_INFO'], url)
        self.assertTrue(OrganizerRequest.objects.exists())

    def test_return_link_to_another_site_is_ignored(self):
        self.assertContains(self.sign_up(next='https://evil.example/'), 'waiting for approval')

    def test_home_offers_it_to_visitors_and_players_but_not_organizers(self):
        event = make_event(make_user('director', organizer=True))
        home = reverse('events:sport_home', args=[event.sport.slug])
        self.assertContains(self.client.get(home), self.URL + '?as=organizer')
        self.client.login(username=make_user('pat').username, password=PASSWORD)
        self.assertContains(self.client.get(home), reverse('events:org_start'))
        self.client.login(username=event.director.username, password=PASSWORD)
        self.assertNotContains(self.client.get(home), 'Become an organizer')

    def test_signed_in_player_on_the_organizer_link_goes_to_the_request(self):
        self.client.login(username=make_user('pat').username, password=PASSWORD)
        self.assertRedirects(self.client.get(self.URL + '?as=organizer'), reverse('events:org_start'))


class DemoResetTests(TestCase):
    def seed(self, *args):
        call_command('seed_demo', *args, stdout=StringIO())

    def test_reset_twice_gives_the_same_demo(self):
        self.seed()
        before = (Event.objects.count(), User.objects.count())
        self.seed('--reset')
        self.seed('--reset')
        self.assertEqual((Event.objects.count(), User.objects.count()), before)

    def test_reset_spares_other_peoples_events(self):
        self.seed()
        owner = make_user('realowner', organizer=True)
        event = make_event(owner, name='Real League')
        div = make_division(event, capacity=6)
        pat = User.objects.get(email='player@example.com')
        registration.register(pat, div, partner='p01@example.com', by_staff=True)
        add_teams(div, 1)
        week = make_meeting(event, 1, matches_per_entry=1)
        scheduling.generate_meeting(week)
        scheduling.publish_meeting(week)
        scoring.record_score(week.matches.get(), owner, 11, 3)
        self.seed('--reset')
        event.refresh_from_db()
        self.assertEqual(event.divisions.get().active_entries().count(), 2)
        m = event.matches.get()
        self.assertEqual((m.score_a, m.score_b), (11, 3))
        self.assertIn(pat.pk, m.lineup.values_list('user_id', flat=True))
        self.assertEqual(Event.objects.filter(name='Riverside Tuesday League').count(), 1)

    def test_reset_spares_events_made_while_signed_in_as_the_demo_director(self):
        self.seed()
        director = User.objects.get(email='director@example.com')
        mine = make_event(director, name='My own event')
        Division.objects.create(event=mine, level='advanced', category='mixed', format=Division.FIXED, capacity=4)
        self.seed('--reset')
        mine.refresh_from_db()
        self.assertEqual(mine.director.email, 'director@example.com')
        self.assertEqual(mine.divisions.count(), 1)

    def test_reset_never_touches_a_same_named_event_of_someone_else(self):
        self.seed()
        real = make_event(make_user('realowner', organizer=True), name='Harvest Cup')
        self.seed('--reset')
        self.assertTrue(Event.objects.filter(pk=real.pk).exists())

    def test_reset_keeps_accounts_that_are_not_part_of_the_demo(self):
        self.seed()
        mine = User.objects.create_user('me@example.com', 'me@example.com', PASSWORD)
        self.seed('--reset')
        self.assertTrue(User.objects.filter(pk=mine.pk).exists())

    def test_reset_restores_demo_passwords_and_profiles(self):
        self.seed()
        u = User.objects.get(email='director@example.com')
        make_event(u, name='Keep me')
        original = u.password
        u.set_password('changed-it-123')
        u.save()
        u.player.is_organizer = False
        u.player.save()
        self.seed('--reset')
        u = User.objects.get(email='director@example.com')
        self.assertNotEqual(u.password, original)
        self.assertFalse(u.check_password('changed-it-123'))
        self.assertTrue(u.player.is_organizer)

    def test_demo_dates_are_current(self):
        self.seed()
        self.assertTrue(Event.objects.get(name='Riverside Tuesday League').is_live_now)
        self.assertTrue(Event.objects.get(name='Saturday Scramble Social').is_registration_open)
