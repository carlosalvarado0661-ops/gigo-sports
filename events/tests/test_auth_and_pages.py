"""Login, logout, signup and navigation after the Learning Log cleanup."""
import re

from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from events.models import Event
from .factories import PASSWORD, add_teams, make_division, make_event, make_meeting, make_user


class AuthTests(TestCase):
    def test_signup_logs_in_and_lands_on_pickleball_home(self):
        resp = self.client.post(reverse('users:register'), {
            'email': 'New.Player@Test.example', 'display_name': 'New Player', 'skill_level': 'beginner',
            'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951'})
        self.assertRedirects(resp, reverse('events:home'))
        home = self.client.get(reverse('events:sport_home', args=['pickleball']))
        self.assertTrue(home.context['user'].is_authenticated)
        self.assertEqual(home.context['user'].email, 'new.player@test.example')
        self.assertContains(home, 'Open for registration')

    def test_signup_returns_to_next(self):
        target = '/e/some-event/register/?d=3'
        resp = self.client.post(reverse('users:register'), {
            'email': 'x@test.example', 'display_name': 'X', 'skill_level': 'beginner',
            'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951', 'next': target})
        self.assertRedirects(resp, target, fetch_redirect_response=False)

    def test_duplicate_email_rejected(self):
        make_user('dup')
        resp = self.client.post(reverse('users:register'), {
            'email': 'DUP@test.example', 'display_name': 'D', 'skill_level': 'beginner',
            'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951'})
        self.assertContains(resp, 'already exists')

    def test_email_login_redirects_to_app(self):
        make_user('pat')
        resp = self.client.post(reverse('users:login'), {'username': 'PAT@test.example', 'password': PASSWORD})
        self.assertRedirects(resp, reverse('events:home'))

    def test_login_returns_to_registration(self):
        make_user('pat')
        nxt = '/e/x/register/?d=1'
        resp = self.client.post(reverse('users:login'), {'username': 'pat@test.example', 'password': PASSWORD,
                                                         'next': nxt})
        self.assertRedirects(resp, nxt, fetch_redirect_response=False)

    def test_bad_password(self):
        make_user('pat')
        resp = self.client.post(reverse('users:login'), {'username': 'pat@test.example', 'password': 'nope'})
        self.assertContains(resp, 'do not match')

    def test_logout_is_post_only_with_csrf_and_goes_to_public_events(self):
        u = make_user('pat')
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse('users:logout')).status_code, 405)
        resp = self.client.post(reverse('users:logout'))
        self.assertRedirects(resp, reverse('events:public_events'))
        csrf_client = self.client_class(enforce_csrf_checks=True)
        csrf_client.force_login(u)
        self.assertEqual(csrf_client.post(reverse('users:logout')).status_code, 403)


class NavigationTests(TestCase):
    """Crawl every navigation link for each role: no Learning Log pages, no broken links."""

    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, status=Event.STATUS_LIVE)
        d = make_division(self.event, capacity=6)
        add_teams(d, 4)
        m = make_meeting(self.event, matches_per_entry=2)
        from events.services import scheduling
        scheduling.generate_meeting(m)
        scheduling.publish_meeting(m)

    def crawl(self, client, start):
        seen, queue, bad = set(), list(start), []
        while queue:
            url = queue.pop()
            if url in seen:
                continue
            seen.add(url)
            resp = client.get(url)
            if resp.status_code not in (200, 302):
                bad.append((url, resp.status_code))
                continue
            if resp.status_code == 302 or 'text/html' not in resp.get('Content-Type', ''):
                continue
            html = resp.content.decode()
            self.assertNotIn('Learning Log', html, url)
            self.assertNotIn('topics', html.lower().replace('topic=', ''), url)
            for href in re.findall(r'href="(/[^"#]*)"', html):
                href = href.replace('&amp;', '&')
                if href.startswith(('/static/', '/admin/')) or 'qr.svg' in href:
                    continue
                # Login/signup links carry ?next=<current page>; follow each page once.
                href = re.sub(r'[?&]next=[^&]*', '', href)
                queue.append(href)
        return seen, bad

    def test_anonymous_crawl(self):
        seen, bad = self.crawl(self.client, ['/'])
        self.assertEqual(bad, [])
        self.assertIn('/events/', seen)

    def test_director_crawl(self):
        self.client.force_login(self.director)
        seen, bad = self.crawl(self.client, ['/', '/organize/'])
        self.assertEqual(bad, [])
        self.assertTrue(any(u.startswith('/organize/') for u in seen))
        self.assertGreater(len(seen), 15)

    def test_old_learning_log_urls_are_gone(self):
        for name in ('topics', 'new_topic'):
            with self.assertRaises(NoReverseMatch):
                reverse(f'MainApp:{name}')
        self.assertEqual(self.client.get('/topics').status_code, 404)
        self.assertEqual(self.client.get('/new_topic/').status_code, 404)

    def test_home_is_pickleball(self):
        resp = self.client.get('/', follow=True)
        self.assertContains(resp, 'Choose your sport')
        resp = self.client.get(reverse('events:sport_home', args=['pickleball']))
        self.assertContains(resp, 'Live now')
        self.assertContains(resp, self.event.name)
        self.assertContains(resp, '<title>Pickleball · GIGO Sports</title>', html=False)


class InstallableAppTests(TestCase):
    """Phones can install GIGO Sports; nothing private is cached for offline use."""

    def test_manifest_and_icons(self):
        from django.contrib.staticfiles import finders
        data = self.client.get(reverse('events:manifest')).json()
        self.assertEqual((data['name'], data['display'], data['start_url']), ('GIGO Sports', 'standalone', '/'))
        for icon in data['icons']:
            self.assertIsNotNone(finders.find(icon['src'].replace('/static/', '', 1)), icon['src'])
        self.assertContains(self.client.get('/'), 'rel="manifest"')

    def test_service_worker_only_caches_the_offline_page(self):
        resp = self.client.get('/sw.js')
        self.assertEqual(resp['Content-Type'], 'text/javascript')
        self.assertEqual(resp.content.decode().count('c.add('), 1)
        self.assertNotIn('c.put(', resp.content.decode())

    def test_offline_page_has_no_account_details(self):
        self.client.force_login(make_user('pat', 'Pat Private'))
        self.assertNotContains(self.client.get('/offline/'), 'Pat Private')

    def test_logout_available_on_phone_account_page(self):
        self.client.force_login(make_user('pat'))
        page = self.client.get(reverse('users:profile'))
        self.assertContains(page, 'btn light block">Log out')
