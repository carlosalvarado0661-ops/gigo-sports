"""Small helpers for running on Render. Locally none of them is used.

* ``database_from_url`` reads the DATABASE_URL Render gives a PostgreSQL database.
* ``ClientAddressMiddleware`` puts the visitor's own address in REMOTE_ADDR. On
  Render every request arrives from Render's proxy, so without it the login and
  join-code limits (users/throttle.py) would count every visitor as one.
"""
from urllib.parse import parse_qsl, unquote, urlparse

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def database_from_url(url):
    """Django DATABASES entry for postgres://user:password@host:port/name?sslmode=require."""
    parts = urlparse(url)
    if parts.scheme not in ('postgres', 'postgresql'):
        raise ImproperlyConfigured('DATABASE_URL must be a postgres:// or postgresql:// address.')
    name = unquote(parts.path.lstrip('/'))
    if not name or not parts.hostname:
        raise ImproperlyConfigured('DATABASE_URL needs a host and a database name.')
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': name,
        'USER': unquote(parts.username or ''),
        'PASSWORD': unquote(parts.password or ''),
        'HOST': parts.hostname,
        'PORT': str(parts.port or ''),
        'CONN_MAX_AGE': 60,              # reuse connections between requests
        'CONN_HEALTH_CHECKS': True,      # and drop one the database has closed
        'OPTIONS': dict(parse_qsl(parts.query)),
    }


class ClientAddressMiddleware:
    """REMOTE_ADDR from X-Forwarded-For, counted from the right.

    Proxies add the address they received the request from at the end, so the
    entry PROXY_HOPS from the right was written by our own proxy and cannot be
    faked by the visitor. Entries further left can. PROXY_HOPS is 0 locally,
    where nothing is changed.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.hops = getattr(settings, 'PROXY_HOPS', 0)

    def __call__(self, request):
        if self.hops:
            chain = [p.strip() for p in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if p.strip()]
            if len(chain) >= self.hops:
                request.META['REMOTE_ADDR'] = chain[-self.hops]
        return self.get_response(request)
