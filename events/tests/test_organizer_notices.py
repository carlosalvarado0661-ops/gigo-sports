"""Organizer requests: admins are emailed, people are answered in the app; a second copy keeps its own cookies."""
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from events.models import Alert
from events.services import organizers
from users.models import OrganizerRequest
from .factories import PASSWORD, make_user

User = get_user_model()
DETAILS = {'organization': 'Oak Courts Club', 'location': 'Waco, TX', 'note': 'Six outdoor courts.'}


class Base(TestCase):
    def setUp(self):
        self.user = make_user('nia', 'Nia Cole')
        self.admin = make_user('boss')
        User.objects.filter(pk=self.admin.pk).update(is_superuser=True)

    def ask(self, **over):
        self.client.login(username=self.user.username, password=PASSWORD)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('events:org_start'), DETAILS | over, follow=True)


class EmailTests(Base):
    def test_admins_get_one_email_with_the_details_and_a_link(self):
        self.ask()
        (msg,) = mail.outbox
        self.assertEqual(msg.to, [self.admin.email])
        self.assertIn('Oak Courts Club', msg.subject)
        for text in ('Nia Cole', self.user.email, 'Waco, TX', 'Six outdoor courts.', 'http://testserver/organize/requests/'):
            self.assertIn(text, msg.body)

    def test_correcting_a_waiting_request_does_not_email_again(self):
        self.ask()
        self.ask(organization='Oak Courts and Friends')
        self.assertEqual(len(mail.outbox), 1)

    def test_asking_again_after_a_decline_emails_again(self):
        self.ask()
        organizers.decide(self.admin, OrganizerRequest.objects.get().pk, approve=False)
        self.ask(note='More details')
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(ORGANIZER_REQUEST_EMAILS=['owner@club.example', 'help@club.example'])
    def test_a_chosen_address_replaces_the_admins(self):
        self.ask()
        self.assertEqual(mail.outbox[0].to, ['owner@club.example', 'help@club.example'])

    def test_inactive_admins_and_players_are_not_emailed(self):
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        make_user('organizer', organizer=True)
        self.ask()
        self.assertEqual(mail.outbox, [])
        self.assertTrue(OrganizerRequest.objects.exists())

    def test_a_mail_failure_never_loses_the_request(self):
        with mock.patch('events.services.organizers.send_mail', side_effect=OSError('mail down')):
            r = self.ask()
        self.assertContains(r, 'waiting for approval')
        self.assertTrue(OrganizerRequest.objects.exists())

    def test_signing_up_as_organizer_emails_too(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('users:register'), {
                'role': 'organizer', 'first_name': 'Ola', 'last_name': 'Reed', 'email': 'ola@test.example',
                'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951',
                'org-organization': 'Elm Club', 'org-location': 'Austin, TX', 'org-note': ''})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Elm Club', mail.outbox[0].subject)

    def test_nothing_is_emailed_if_the_request_fails(self):
        self.ask(organization='', location='')
        self.assertEqual(mail.outbox, [])


class AnswerTests(Base):
    def setUp(self):
        super().setUp()
        self.ask()
        self.req = OrganizerRequest.objects.get()

    def updates(self):
        self.client.login(username=self.user.username, password=PASSWORD)
        return self.client.get(reverse('events:alerts'))

    def test_approval_appears_under_updates_and_leads_to_organize(self):
        organizers.decide(self.admin, self.req.pk, approve=True)
        page = self.updates()
        self.assertContains(page, 'Your organizer request was approved')
        self.assertContains(page, 'GIGO Sports')
        self.assertContains(self.client.get(reverse('events:my_events')), 'aria-label="1 new"')
        alert = Alert.objects.get(user=self.user)
        self.assertRedirects(self.client.get(reverse('events:alert_open', args=[alert.pk])), reverse('events:org_dashboard'),
                             fetch_redirect_response=False)
        self.assertIsNotNone(Alert.objects.get(pk=alert.pk).read_at)

    def test_decline_appears_and_leads_back_to_the_request(self):
        organizers.decide(self.admin, self.req.pk, approve=False)
        self.assertContains(self.updates(), 'was not approved')
        alert = Alert.objects.get(user=self.user)
        self.assertRedirects(self.client.get(reverse('events:alert_open', args=[alert.pk])), reverse('events:org_start'))

    def test_added_by_email_and_removed_are_told(self):
        organizers.add_by_email(self.admin, self.user.email)
        organizers.add_by_email(self.admin, self.user.email)          # already an organizer: no second notice
        organizers.remove(self.user.pk)
        texts = list(Alert.objects.filter(user=self.user).order_by('pk').values_list('text', flat=True))
        self.assertEqual(texts, ['You can now create events under Organize.',
                                 'You can no longer create new events. The events you already run stay yours.'])

    def test_only_the_person_asking_is_told(self):
        organizers.decide(self.admin, self.req.pk, approve=True)
        self.assertEqual(list(Alert.objects.values_list('user', flat=True)), [self.user.pk])

    def test_a_refused_decision_tells_nobody(self):
        organizers.decide(self.admin, self.req.pk, approve=True)
        with self.assertRaises(organizers.OrganizerError):
            organizers.decide(self.admin, self.req.pk, approve=False)
        self.assertEqual(Alert.objects.count(), 1)


class CookieTests(TestCase):
    def settings_with(self, **env):
        code = ('import os, django; os.environ["DJANGO_SETTINGS_MODULE"]="pickleball_site.settings"; '
                'from django.conf import settings as s; print(s.SESSION_COOKIE_NAME, s.CSRF_COOKIE_NAME)')
        out = subprocess.run([sys.executable, '-c', code], env={**os.environ, **env}, capture_output=True, text=True,
                             cwd=Path(__file__).resolve().parents[2])
        return out.stdout.split()

    def test_normal_copy_uses_the_usual_names(self):
        self.assertEqual(self.settings_with(DJANGO_COOKIE_PREFIX=''), ['sessionid', 'csrftoken'])

    def test_phone_test_uses_its_own_names(self):
        src = (Path(__file__).resolve().parents[2] / 'phone_test.py').read_text(encoding='utf-8')
        self.assertIn("'DJANGO_COOKIE_PREFIX': 'phonetest_'", src)
        self.assertEqual(self.settings_with(DJANGO_COOKIE_PREFIX='phonetest_'), ['phonetest_sessionid', 'phonetest_csrftoken'])

    @override_settings(SESSION_COOKIE_NAME='phonetest_sessionid', CSRF_COOKIE_NAME='phonetest_csrftoken')
    def test_logging_in_still_works_with_other_names(self):
        user = make_user('pat')
        r = self.client.post(reverse('users:login'), {'username': user.email, 'password': PASSWORD})
        self.assertIn('phonetest_sessionid', r.cookies)
        self.assertNotIn('sessionid', r.cookies)
