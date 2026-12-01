"""Password reset and the login limit."""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from events.tests.factories import PASSWORD, make_user
from users import throttle
from users.models import Attempt

LOGIN, RESET, SENT = reverse('users:login'), reverse('users:reset'), reverse('users:reset_sent')
NEW = 'brand-new-pass-773'


class Base(TestCase):
    def setUp(self):
        self.user = make_user('pat', 'Pat Player')

    def login(self, password=PASSWORD, email=None, client=None, **kw):
        return (client or self.client).post(LOGIN, {'username': email or self.user.email, 'password': password}, **kw)

    def signed_in(self, client=None):
        return '_auth_user_id' in (client or self.client).session

    def fail(self, times, **kw):
        for _ in range(times):
            r = self.login('wrong', **kw)
        return r

    def later(self, **kw):
        return mock.patch('users.throttle.timezone.now', return_value=timezone.now() + timedelta(**kw))


class LoginLimitTests(Base):
    def test_four_mistakes_then_the_right_password_works(self):
        self.fail(4)
        self.login()
        self.assertTrue(self.signed_in())

    def test_five_mistakes_block_even_the_right_password(self):
        self.fail(5)
        r = self.login()
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, 'Too many tries', status_code=429)
        self.assertContains(r, RESET, status_code=429)
        self.assertFalse(self.signed_in())

    def test_the_block_ends_after_fifteen_minutes_even_if_tried_again(self):
        self.fail(5)
        with self.later(minutes=10):
            for _ in range(6):
                self.login()
        with self.later(minutes=16):
            self.login()
        self.assertTrue(self.signed_in())

    def test_success_clears_earlier_mistakes(self):
        self.fail(4)
        self.login()
        self.client.logout()
        self.fail(4)
        self.login()
        self.assertTrue(self.signed_in())

    def test_capitals_and_spaces_do_not_avoid_the_limit(self):
        for email in ('PAT@test.example', ' pat@test.example', 'Pat@Test.Example ', 'pat@test.example', 'pAt@test.example'):
            self.login('wrong', email=email)
        self.assertEqual(self.login().status_code, 429)

    def test_unknown_email_is_treated_the_same(self):
        self.fail(5, email='nobody@test.example')
        unknown = self.login(email='nobody@test.example')
        self.fail(5)
        known = self.login()
        self.assertEqual((unknown.status_code, known.status_code), (429, 429))
        strip = lambda r: re.sub(r'value="[^"]*"', '', r.content.decode())
        self.assertEqual(strip(unknown), strip(known))

    def test_one_player_does_not_block_another_on_the_same_wifi(self):
        other = make_user('sam')
        self.fail(5)
        self.login(email=other.email)
        self.assertTrue(self.signed_in())

    def test_someone_elsewhere_does_not_block_the_owner(self):
        self.fail(5, REMOTE_ADDR='10.0.0.9')
        self.login()
        self.assertTrue(self.signed_in())

    def test_many_addresses_guessing_one_account_are_blocked(self):
        for i in range(throttle.LOGIN_PER_EMAIL):
            self.login('wrong', REMOTE_ADDR=f'10.0.1.{i}')
        self.assertEqual(self.login(REMOTE_ADDR='10.9.9.9').status_code, 429)

    def test_one_address_guessing_many_accounts_is_blocked(self):
        for i in range(throttle.LOGIN_PER_ADDRESS):
            self.login('wrong', email=f'guess{i}@test.example')
        self.assertEqual(self.login().status_code, 429)

    def test_forwarded_header_cannot_be_faked_to_avoid_it(self):
        for i in range(5):
            self.login('wrong', HTTP_X_FORWARDED_FOR=f'1.2.3.{i}')
        self.assertEqual(self.login(HTTP_X_FORWARDED_FOR='9.9.9.9').status_code, 429)

    def test_own_success_does_not_clear_guesses_at_another_account(self):
        attacker = make_user('attacker')
        self.fail(4)
        self.login(email=attacker.email)
        self.client.logout()
        self.fail(1)
        self.assertEqual(self.login().status_code, 429)

    def test_django_admin_login_is_limited_too(self):
        admin = make_user('boss')
        get_user_model().objects.filter(pk=admin.pk).update(is_staff=True, is_superuser=True)
        url = reverse('admin:login')
        for _ in range(5):
            self.client.post(url, {'username': admin.email, 'password': 'wrong'})
        self.client.post(url, {'username': admin.email, 'password': PASSWORD})
        self.assertFalse(self.signed_in())

    def test_no_email_or_address_is_stored_in_the_clear(self):
        self.login('wrong', email='typed-by-mistake@test.example', REMOTE_ADDR='10.1.2.3')
        a = Attempt.objects.get()
        self.assertNotIn('typed', a.email + a.address)
        self.assertNotIn('10.1.2.3', a.email + a.address)

    def test_old_attempts_are_removed(self):
        self.fail(2)
        Attempt.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.fail(1)
        self.assertEqual(Attempt.objects.count(), 1)

    def test_return_link_survives_a_block(self):
        self.fail(5)
        r = self.client.post(LOGIN, {'username': self.user.email, 'password': 'x', 'next': '/me/'})
        self.assertContains(r, 'value="/me/"', status_code=429)


class PasswordResetTests(Base):
    def ask(self, email=None, client=None, **kw):
        return (client or self.client).post(RESET, {'email': email or self.user.email}, **kw)

    def link(self):
        return re.search(r'https?://[^/]+(/\S+)', mail.outbox[-1].body).group(1)

    def choose(self, link, password=NEW, client=None):
        client = client or self.client
        page = client.get(link, follow=True)
        if not page.context.get('validlink'):
            return page
        return client.post(page.request['PATH_INFO'], {'new_password1': password, 'new_password2': password}, follow=True)

    def test_login_page_links_to_it(self):
        self.assertContains(self.client.get(LOGIN), RESET)

    def test_whole_journey(self):
        self.assertRedirects(self.ask(), SENT)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertIn('GIGO Sports', mail.outbox[0].subject + mail.outbox[0].body)
        r = self.choose(self.link())
        self.assertContains(r, 'Your new password is ready')
        self.assertFalse(self.signed_in())
        self.assertEqual(self.login().status_code, 200)      # old password no longer works
        self.login(NEW)
        self.assertTrue(self.signed_in())

    def test_the_link_works_once(self):
        self.ask()
        link = self.link()
        self.choose(link)
        other = Client()
        self.assertContains(other.get(link, follow=True), 'link has expired')

    def test_the_link_expires(self):
        self.ask()
        link = self.link()
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertContains(self.client.get(link, follow=True), 'link has expired')

    def test_a_made_up_link_is_refused(self):
        r = self.client.get(reverse('users:reset_confirm', args=['MQ', 'abc-def']))
        self.assertContains(r, 'link has expired')

    def test_unknown_email_gets_the_same_answer_and_no_mail(self):
        known, unknown = self.ask(), self.ask('nobody@test.example')
        self.assertEqual((known.status_code, known.url), (unknown.status_code, unknown.url))
        self.assertEqual(len(mail.outbox), 1)

    def test_inactive_account_gets_no_mail(self):
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        self.ask()
        self.assertEqual(mail.outbox, [])

    def test_weak_password_is_refused(self):
        self.ask()
        r = self.choose(self.link(), '12345678')
        self.assertContains(r, 'too common')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_reset_signs_out_other_devices(self):
        phone = Client()
        self.login(client=phone)
        self.ask()
        self.choose(self.link())
        self.assertEqual(phone.get(reverse('users:profile')).status_code, 302)

    def test_reset_ends_a_login_block_for_the_owner(self):
        self.fail(5)
        self.ask()
        self.choose(self.link())
        self.login(NEW)
        self.assertTrue(self.signed_in())

    def test_reset_emails_are_limited_per_account(self):
        for _ in range(throttle.RESET_PER_EMAIL + 2):
            self.assertRedirects(self.ask(), SENT)      # same answer, so nothing is revealed
        self.assertEqual(len(mail.outbox), throttle.RESET_PER_EMAIL)
        with self.later(minutes=61):
            self.ask()
        self.assertEqual(len(mail.outbox), throttle.RESET_PER_EMAIL + 1)

    def test_reset_emails_are_limited_per_address(self):
        for i in range(throttle.RESET_PER_ADDRESS):
            self.ask(f'nobody{i}@test.example')
        self.ask()
        self.assertEqual(mail.outbox, [])

    def test_asking_for_a_reset_does_not_block_logging_in(self):
        for _ in range(10):
            self.ask()
        self.login()
        self.assertTrue(self.signed_in())

    def test_pages_do_not_leak_the_token(self):
        self.ask()
        r = self.client.get(self.link())
        self.assertEqual(r.status_code, 302)
        self.assertNotIn(self.link().rstrip('/').rsplit('/', 1)[-1], r.url)

    def test_a_foreign_host_cannot_be_put_in_the_email(self):
        self.assertEqual(self.ask(headers={'host': 'evil.example'}).status_code, 400)
        self.assertEqual(mail.outbox, [])
