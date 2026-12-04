"""
Django settings for GIGO Sports.

With no environment variables this is the local setup: DEBUG on, a SQLite file
inside the PickleballApp folder, email printed to the console.

On Render (see README, "Deploying to Render") environment variables switch on
the deployed setup: DATABASE_URL (PostgreSQL), DJANGO_SECRET_KEY, DJANGO_DEBUG=0,
HTTPS-only cookies, and static files served by WhiteNoise. Render sets RENDER and
RENDER_EXTERNAL_HOSTNAME itself.
"""

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .deploy import database_from_url

BASE_DIR = Path(__file__).resolve().parent.parent

# Local-only key. Override with the DJANGO_SECRET_KEY environment variable.
# This is NOT the key of any deployed site.
SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'local-dev-only-#ls*w_nqnud%ev)40)(dl21y412y!bp(is4vm%-7aqs)v3t+1^',
)

DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'

# Running as the live site: on Render (which sets RENDER=true) or when DJANGO_DEPLOYED=1.
DEPLOYED = os.environ.get('RENDER') == 'true' or os.environ.get('DJANGO_DEPLOYED') == '1'
if DEPLOYED and (DEBUG or 'DJANGO_SECRET_KEY' not in os.environ):
    raise ImproperlyConfigured('The live site needs DJANGO_DEBUG=0 and its own DJANGO_SECRET_KEY.')

ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
# Allow phones on the same Wi-Fi to reach `runserver 0.0.0.0:8000` if desired.
_extra_hosts = os.environ.get('DJANGO_EXTRA_HOSTS', '')
ALLOWED_HOSTS += [h.strip() for h in _extra_hosts.split(',') if h.strip()]
# The live site's own name(s): Render's onrender.com address, plus any custom domain.
_live_hosts = [h.strip() for h in [os.environ.get('RENDER_EXTERNAL_HOSTNAME', '')]
               + os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',') if h.strip()]
ALLOWED_HOSTS += _live_hosts
CSRF_TRUSTED_ORIGINS = [f'https://{h}' for h in _live_hosts]


INSTALLED_APPS = [
    'users',
    'events',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

MIDDLEWARE = [
    'pickleball_site.deploy.ClientAddressMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'pickleball_site.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'events.context_processors.nav',
            ],
        },
    },
]

WSGI_APPLICATION = 'pickleball_site.wsgi.application'


# Database: local SQLite file inside PickleballApp, or PostgreSQL from DATABASE_URL.
# With SQLite, transaction_mode IMMEDIATE makes every atomic block take the write
# lock up front, so two registrations for the last spot are serialized. PostgreSQL
# serializes them with the row lock registration already takes (select_for_update).
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        # Another file name may be chosen (phone_test.py does), but always inside PickleballApp.
        'NAME': BASE_DIR / (Path(os.environ.get('DJANGO_DB', '')).name or 'db.sqlite3'),
        'OPTIONS': {
            'transaction_mode': 'IMMEDIATE',
            'timeout': 20,
        },
        'TEST': {
            # A file-based test database lets the concurrency test use
            # real separate connections.
            'NAME': BASE_DIR / 'test_db.sqlite3',
        },
    }
}
if os.environ.get('DATABASE_URL'):
    DATABASES['default'] = database_from_url(os.environ['DATABASE_URL'])

AUTHENTICATION_BACKENDS = [
    'users.backends.EmailBackend',
    'django.contrib.auth.backends.ModelBackend',
]

if sys.argv[1:2] == ['test']:
    # Speed up the test suite only; real accounts always use Django's default hasher.
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'America/Chicago'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
# `collectstatic` gathers every static file here; WhiteNoise serves them on the live site.
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    # Live: compressed files with content hashes in their names, cached for a year.
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage' if DEPLOYED
                    else 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}

# Uploaded profile photos. Served only through a signed-in view, never as public files.
# On Render, point DJANGO_MEDIA_ROOT at a persistent disk; otherwise photos vanish on each deploy.
MEDIA_ROOT = Path(os.environ['DJANGO_MEDIA_ROOT']) if os.environ.get('DJANGO_MEDIA_ROOT') else BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Email is printed to the console (on Render: the service's logs) unless an SMTP server is set.
if os.environ.get('EMAIL_HOST'):
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    EMAIL_HOST = os.environ['EMAIL_HOST']
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
    EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', '1') == '1'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
DEFAULT_FROM_EMAIL = os.environ.get('DJANGO_FROM_EMAIL', 'GIGO Sports <no-reply@localhost>')

# Reset links last one hour.
PASSWORD_RESET_TIMEOUT = 60 * 60

# A second copy on the same computer (phone_test.py) uses its own cookie names, so logging in
# there does not log you out here: browsers share cookies between ports of one address.
_COOKIE_PREFIX = os.environ.get('DJANGO_COOKIE_PREFIX', '')
SESSION_COOKIE_NAME = f'{_COOKIE_PREFIX}sessionid'
CSRF_COOKIE_NAME = f'{_COOKIE_PREFIX}csrftoken'

# Who is emailed about new organizer requests (comma-separated). When empty, every active site admin.
ORGANIZER_REQUEST_EMAILS = [e.strip() for e in os.environ.get('GIGO_ORGANIZER_EMAILS', '').split(',') if e.strip()]

LOGIN_URL = 'users:login'
LOGIN_REDIRECT_URL = 'events:home'
LOGOUT_REDIRECT_URL = 'events:public_events'

# Discover shows events near this city until a visitor picks another one (slug of an events.City).
GIGO_DEFAULT_CITY = os.environ.get('GIGO_DEFAULT_CITY', 'waco-tx')

# Live site only: HTTPS everywhere, and the visitor's real address from Render's proxy.
PROXY_HOPS = int(os.environ.get('DJANGO_PROXY_HOPS', '1')) if DEPLOYED else 0
if DEPLOYED:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Browsers remember to use HTTPS only. Starts at one hour; raise it once the site is settled.
    SECURE_HSTS_SECONDS = int(os.environ.get('DJANGO_HSTS_SECONDS', '3600'))
    # Not for an onrender.com address: its other subdomains are other Render customers' sites, and the
    # browser preload list is a long commitment. Revisit both with a custom domain of your own.
    SILENCED_SYSTEM_CHECKS = ['security.W005', 'security.W021']
    LOGGING = {
        'version': 1,
        'disable_existing_loggers': False,
        'handlers': {'console': {'class': 'logging.StreamHandler'}},
        'root': {'handlers': ['console'], 'level': 'WARNING'},     # errors appear in Render's logs
    }
