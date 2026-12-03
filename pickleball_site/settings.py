"""
Django settings for the local GIGO Sports pilot.

This configuration is for local development only. It always uses a SQLite
database file stored inside the PickleballApp folder.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Local-only key. Override with the DJANGO_SECRET_KEY environment variable.
# This is NOT the key of any deployed site.
SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'local-dev-only-#ls*w_nqnud%ev)40)(dl21y412y!bp(is4vm%-7aqs)v3t+1^',
)

DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'

ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
# Allow phones on the same Wi-Fi to reach `runserver 0.0.0.0:8000` if desired.
_extra_hosts = os.environ.get('DJANGO_EXTRA_HOSTS', '')
ALLOWED_HOSTS += [h.strip() for h in _extra_hosts.split(',') if h.strip()]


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
    'django.middleware.security.SecurityMiddleware',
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


# Database: local SQLite file inside PickleballApp.
# transaction_mode IMMEDIATE makes every atomic block take the write lock up
# front, so two registrations for the last spot are serialized.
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

# Uploaded profile photos. Served only through a signed-in view, never as public files.
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Email goes to the console during local development.
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
DEFAULT_FROM_EMAIL = 'GIGO Sports <no-reply@localhost>'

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
