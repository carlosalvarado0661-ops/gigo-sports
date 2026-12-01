"""Lets phones install GIGO Sports to the home screen.

The service worker never caches pages (they can be private or out of date on
event day). It only shows a friendly offline page when the network is down.
"""
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static


def manifest(request):
    return JsonResponse({
        'id': '/',
        'name': 'GIGO Sports',
        'short_name': 'GIGO Sports',
        'description': 'Join events, see your next match and follow live scores.',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#ffffff',
        'theme_color': '#ffffff',
        'icons': [
            {'src': static('events/icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
            {'src': static('events/icons/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
            {'src': static('events/icons/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png',
             'purpose': 'maskable'},
        ],
    }, content_type='application/manifest+json')


def service_worker(request):
    js = """const CACHE = 'gigo-offline-v1';
const OFFLINE = '/offline/';
self.addEventListener('install', e => e.waitUntil(
  caches.open(CACHE).then(c => c.add(new Request(OFFLINE, {cache: 'reload'}))).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  if (e.request.mode === 'navigate' && e.request.method === 'GET') {
    e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
  }
});
"""
    resp = HttpResponse(js, content_type='text/javascript')
    resp['Cache-Control'] = 'no-cache'
    return resp


def offline(request):
    """Self-contained page: it must not include anything about the signed-in user."""
    return render(request, 'events/offline.html')
