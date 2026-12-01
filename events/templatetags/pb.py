import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from users.models import display_name_for

register = template.Library()

# One outline icon set (24px grid, 2px stroke).
ICONS = {
    'home': '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    'calendar': '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    'ticket': '<path d="M9 11l3 3 8-8"/><path d="M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/>',
    'organize': '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2" fill="#fff"/><circle cx="15" cy="12" r="2" fill="#fff"/><circle cx="8" cy="18" r="2" fill="#fff"/>',
    'pencil': '<path d="M4 20l1-4L16 5l3 3L8 19z"/><path d="M14 7l3 3"/>',
    'back': '<path d="M15 5l-7 7 7 7"/>',
    'user': '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
    'paddle': '<path d="M14.5 3.5a6 6 0 0 1 4 10l-3 3a3 3 0 0 1-4.200 0l-3.800-3.800a3 3 0 0 1 0-4.200l3-3a6 6 0 0 1 4-2z"/><path d="M9 15l-5.500 5.500"/>',
    'ball': '<circle cx="12" cy="12" r="9"/><path d="M5.600 5.600a9 9 0 0 1 0 12.800M18.400 5.600a9 9 0 0 0 0 12.800"/>',
    'chevron': '<path d="M9 6l6 6-6 6"/>',
    'switch': '<path d="M7 4L3 8l4 4M3 8h14M17 12l4 4-4 4M21 16H7"/>',
    'login': '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3"/>',
    'trophy': '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M7 6H4v1a4 4 0 0 0 4 4M17 6h3v1a4 4 0 0 1-4 4"/>',
}


@register.simple_tag
def asset(path):
    """Static URL that changes whenever the file does, so phones never show an old design."""
    found = finders.find(path)
    return f'{static(path)}?v={int(os.path.getmtime(found))}' if found else static(path)


@register.simple_tag
def icon(name):
    return format_html('<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
                       'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>',
                       mark_safe(ICONS[name]))


@register.filter
def display(user):
    """Public name of an account; never its email."""
    return display_name_for(user)


@register.filter
def t12(value):
    """6:20 PM style times."""
    if not value:
        return ''
    return value.strftime('%I:%M %p').lstrip('0')


@register.filter
def get(mapping, key):
    try:
        return mapping.get(key) if hasattr(mapping, 'get') else mapping[key]
    except (KeyError, IndexError, TypeError):
        return None


@register.filter
def contains(collection, item):
    try:
        return item in collection
    except TypeError:
        return False


@register.filter
def signed(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return n
    return f'+{n}' if n > 0 else str(n)


@register.inclusion_tag('events/partials/match_card.html', takes_context=True)
def match_card(context, match, show_score_link=False, show_meta=True, show_time=True, show_division=True,
               done_label='Correct score'):
    return {'m': match, 'show_score_link': show_score_link, 'show_meta': show_meta, 'show_time': show_time,
            'show_division': show_division, 'done_label': done_label,
            'request': context.get('request'), 'user': context.get('user')}
