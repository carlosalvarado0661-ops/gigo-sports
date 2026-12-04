"""The live-site settings: off by default, complete when Render's variables are set."""
import json
import os
import subprocess
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from pickleball_site.deploy import ClientAddressMiddleware, database_from_url

ROOT = Path(__file__).resolve().parents[1]
LIVE = {'RENDER': 'true', 'DJANGO_DEBUG': '0', 'DJANGO_SECRET_KEY': 'test-only-' + 'k' * 50,
        'RENDER_EXTERNAL_HOSTNAME': 'gigo-sports.onrender.com',
        'DATABASE_URL': 'postgresql://gigo:s3cret@db.internal:5432/gigo'}
NAMES = ['DEBUG', 'DEPLOYED', 'ALLOWED_HOSTS', 'CSRF_TRUSTED_ORIGINS', 'SESSION_COOKIE_SECURE', 'CSRF_COOKIE_SECURE',
         'SECURE_SSL_REDIRECT', 'SECURE_HSTS_SECONDS', 'PROXY_HOPS', 'EMAIL_BACKEND']


def settings_with(env, code=None):
    """Load the settings in a fresh Python with exactly these variables (beyond the system's own)."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('DJANGO', 'RENDER', 'DATABASE_URL', 'EMAIL_'))}
    code = code or ('import json, os, django; os.environ["DJANGO_SETTINGS_MODULE"]="pickleball_site.settings"; '
                    'from django.conf import settings as s; '
                    f'print(json.dumps({{n: getattr(s, n, None) for n in {NAMES!r}}} | '
                    '{"ENGINE": s.DATABASES["default"]["ENGINE"], "STATIC": s.STORAGES["staticfiles"]["BACKEND"]}))')
    return subprocess.run([sys.executable, '-c', code], env={**clean, **env}, capture_output=True, text=True, cwd=ROOT)


class DatabaseUrlTests(SimpleTestCase):
    def test_render_postgres_url(self):
        db = database_from_url('postgresql://gigo%40user:p%3Ass@dpg-abc.oregon-postgres.render.com:5433/gigo_db?sslmode=require')
        self.assertEqual((db['ENGINE'], db['NAME'], db['USER'], db['PASSWORD'], db['HOST'], db['PORT']),
                         ('django.db.backends.postgresql', 'gigo_db', 'gigo@user', 'p:ss',
                          'dpg-abc.oregon-postgres.render.com', '5433'))
        self.assertEqual(db['OPTIONS'], {'sslmode': 'require'})
        self.assertTrue(db['CONN_HEALTH_CHECKS'])
        self.assertEqual(database_from_url('postgres://u:p@h/n')['PORT'], '')

    def test_anything_else_is_refused(self):
        for bad in ('sqlite:///db.sqlite3', 'postgres://u:p@h:5432/', 'mysql://u:p@h/n'):
            with self.assertRaises(ImproperlyConfigured):
                database_from_url(bad)


class ClientAddressTests(SimpleTestCase):
    def address(self, hops, forwarded=None):
        request = RequestFactory().get('/', REMOTE_ADDR='10.0.0.9',
                                       **({'HTTP_X_FORWARDED_FOR': forwarded} if forwarded is not None else {}))
        with override_settings(PROXY_HOPS=hops):
            ClientAddressMiddleware(lambda r: None)(request)
        return request.META['REMOTE_ADDR']

    def test_the_entry_our_proxy_wrote_wins_over_anything_the_visitor_sent(self):
        self.assertEqual(self.address(1, '203.0.113.7'), '203.0.113.7')
        self.assertEqual(self.address(1, '1.2.3.4, 203.0.113.7'), '203.0.113.7')     # 1.2.3.4 was typed by the visitor
        self.assertEqual(self.address(2, '1.2.3.4, 203.0.113.7, 10.1.1.1'), '203.0.113.7')

    def test_nothing_changes_locally_or_without_the_header(self):
        self.assertEqual(self.address(0, '1.2.3.4'), '10.0.0.9')
        self.assertEqual(self.address(1), '10.0.0.9')
        self.assertEqual(self.address(2, '1.2.3.4'), '10.0.0.9')


class LimitsBehindTheProxyTests(TestCase):
    @override_settings(PROXY_HOPS=1)
    def test_wrong_codes_are_counted_per_visitor_not_per_proxy(self):
        first, second = Client(HTTP_X_FORWARDED_FOR='198.51.100.1'), Client(HTTP_X_FORWARDED_FOR='198.51.100.2')
        for i in range(20):
            first.get(reverse('events:invite', args=[f'NOPE{i:02d}']))
        self.assertContains(first.get(reverse('events:invite', args=['NOPE99']), follow=True), 'Too many join codes')
        self.assertNotContains(second.get(reverse('events:invite', args=['NOPE99']), follow=True), 'Too many join codes')


class SettingsTests(SimpleTestCase):
    def test_local_defaults_are_unchanged(self):
        out = settings_with({})
        values = json.loads(out.stdout)
        self.assertTrue(values['DEBUG'])
        self.assertFalse(values['DEPLOYED'])
        self.assertEqual(values['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(values['STATIC'], 'django.contrib.staticfiles.storage.StaticFilesStorage')
        self.assertEqual(values['PROXY_HOPS'], 0)
        self.assertFalse(values['SESSION_COOKIE_SECURE'])

    def test_live_settings(self):
        out = settings_with(LIVE)
        self.assertEqual(out.returncode, 0, out.stderr)
        values = json.loads(out.stdout)
        self.assertFalse(values['DEBUG'])
        self.assertIn('gigo-sports.onrender.com', values['ALLOWED_HOSTS'])
        self.assertEqual(values['CSRF_TRUSTED_ORIGINS'], ['https://gigo-sports.onrender.com'])
        self.assertEqual(values['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(values['STATIC'], 'whitenoise.storage.CompressedManifestStaticFilesStorage')
        self.assertTrue(values['SESSION_COOKIE_SECURE'] and values['CSRF_COOKIE_SECURE'] and values['SECURE_SSL_REDIRECT'])
        self.assertEqual((values['SECURE_HSTS_SECONDS'], values['PROXY_HOPS']), (3600, 1))
        self.assertEqual(values['EMAIL_BACKEND'], 'django.core.mail.backends.console.EmailBackend')
        mail = json.loads(settings_with(LIVE | {'EMAIL_HOST': 'smtp.example.test'}).stdout)
        self.assertEqual(mail['EMAIL_BACKEND'], 'django.core.mail.backends.smtp.EmailBackend')

    def test_live_site_refuses_debug_or_the_local_key(self):
        for env in ({**LIVE, 'DJANGO_DEBUG': '1'}, {k: v for k, v in LIVE.items() if k != 'DJANGO_SECRET_KEY'}):
            out = settings_with(env)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn('needs DJANGO_DEBUG=0 and its own DJANGO_SECRET_KEY', out.stderr)

    def test_django_deployment_check_passes(self):
        out = subprocess.run([sys.executable, 'manage.py', 'check', '--deploy', '--fail-level', 'WARNING'],
                             env={**{k: v for k, v in os.environ.items() if not k.startswith(('DJANGO', 'RENDER'))}, **LIVE},
                             capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
