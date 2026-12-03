import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from users.models import display_name_for

register = template.Library()

# A pickleball paddle beside a ball. The ball's holes are cut out, so the background shows through.
PICKLEBALL = ('<g transform="translate(-2.600 2.600) rotate(45 12 12)"><path d="M9.400 .8h5.200a3.100 3.100 0 0 1 3.100 3.100V9c0 2.600-1.500 4.100-3.900 5.100V20a1.800 1.800 0 0 1-3.600 0v-5.900C7.800 13.100 6.300 11.600 6.300 9V3.900A3.100 3.100 0 0 1 9.400 .8z"/><path d="M10.200 16.200h3.600"/></g><path fill="currentColor" stroke="none" fill-rule="evenodd" d="M20.6 0.19999999999999973a3.2 3.2 0 1 1 0 6.4a3.2 3.2 0 1 1 0 -6.4zM20.60 2.80a0.6 0.6 0 1 0 0 1.20a0.6 0.6 0 1 0 0 -1.20zM20.60 1.07a0.48 0.48 0 1 0 0 0.96a0.48 0.48 0 1 0 0 -0.96zM20.60 4.77a0.48 0.48 0 1 0 0 0.96a0.48 0.48 0 1 0 0 -0.96zM18.75 2.92a0.48 0.48 0 1 0 0 0.96a0.48 0.48 0 1 0 0 -0.96zM22.45 2.92a0.48 0.48 0 1 0 0 0.96a0.48 0.48 0 1 0 0 -0.96z"/>')

# One outline icon set (24px grid, 2px stroke).
ICONS = {
    'home': '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    'calendar': '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    'ticket': '<path d="M9 11l3 3 8-8"/><path d="M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/>',
    'organize': '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2" fill="#fff"/><circle cx="15" cy="12" r="2" fill="#fff"/><circle cx="8" cy="18" r="2" fill="#fff"/>',
    'pencil': '<path d="M4 20l1-4L16 5l3 3L8 19z"/><path d="M14 7l3 3"/>',
    'back': '<path d="M15 5l-7 7 7 7"/>',
    'user': '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
    'paddle': PICKLEBALL,
    'ball': '<circle cx="12" cy="12" r="9"/><path d="M5.600 5.600a9 9 0 0 1 0 12.800M18.400 5.600a9 9 0 0 0 0 12.800"/>',
    'people': '<circle cx="8.500" cy="8" r="3.500" fill="currentColor" stroke="none"/><circle cx="16.500" cy="8.500" r="3" fill="currentColor" stroke="none"/><path d="M1.500 19c0-3.700 3-6 7-6s7 2.300 7 6z" fill="currentColor" stroke="none"/><path d="M17 13.200c3.300 0 5.500 2 5.500 5.300V19h-5c0-2.300-.700-4.200-2-5.500.500-.200 1-.300 1.500-.300z" fill="currentColor" stroke="none"/>',
    'close': '<path d="M6 6l12 12M18 6L6 18"/>',
    'bell': '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.500 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    'chevron': '<path d="M9 6l6 6-6 6"/>',
    'pin': '<path d="M12 21s-7-6.200-7-11.500a7 7 0 0 1 14 0C19 14.800 12 21 12 21z"/><circle cx="12" cy="9.500" r="2.500"/>',
    'locate': '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.500"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    'flag': '<path d="M5 21V4"/><path d="M5 4h12l-2.500 4L17 12H5"/>',
    'switch': '<path d="M7 4L3 8l4 4M3 8h14M17 12l4 4-4 4M21 16H7"/>',
    'login': '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3"/>',
    'trophy': '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M7 6H4v1a4 4 0 0 0 4 4M17 6h3v1a4 4 0 0 1-4 4"/>',
}


# Drawn per sport. A sport without its own drawing uses the icon chosen in its settings.
SPORT_ICONS = {
    'pickleball': PICKLEBALL,
    'tennis': '<ellipse cx="14.500" cy="8.500" rx="5" ry="6" transform="rotate(40 14.500 8.500)"/><path d="M10.600 13.200L4 20.500M11 6.500l7 5M13.500 4.200l5.300 3.800M18.800 5.500l-6.500 7M16 3.500l-5.500 6"/><circle cx="19" cy="18.500" r="2.200"/>',
    'padel': '<path d="M14 3a6 6 0 0 1 4.200 10.200l-1.700 1.700a3.500 3.500 0 0 1-4.600.300L8.800 18.300"/><path d="M14 3a6 6 0 0 0-4.200 1.800L8.100 6.500a3.500 3.500 0 0 0-.300 4.600l1.700 2.500-5.500 6.900"/><g fill="currentColor" stroke="none"><circle cx="14" cy="7" r=".900"/><circle cx="11" cy="9" r=".900"/><circle cx="16.500" cy="9.500" r=".900"/><circle cx="13.500" cy="11.500" r=".900"/></g>',
    'badminton': '<path d="M9.500 14.500L4 5l4 1 1-4 4 2.500L17 3l.500 4L21 8l-6.500 7.500"/><path d="M9.500 14.500a3.500 3.500 0 1 0 5 1"/><path d="M8 6l4 7M13 4.500l.500 8"/>',
    'table-tennis': '<circle cx="9.500" cy="9.500" r="6.500"/><path d="M14.100 14.100l6 6M12.700 15.200l2.500-2.500" /><circle cx="19.500" cy="8" r="2" fill="currentColor" stroke="none"/>',
    'basketball': '<circle cx="12" cy="12" r="9"/><path d="M12 3v18M3 12h18M5.600 5.600c3.500 3.500 3.500 9.300 0 12.800M18.400 5.600c-3.500 3.500-3.500 9.300 0 12.800"/>',
    'volleyball': '<circle cx="12" cy="12" r="9"/><path d="M12 12c0-4 2-7 5-8M12 12c3.500 2 7 2 9-.500M12 12c-3.500 2-5 5-4.500 8.500M9 3.500C8 7 9 10 12 12M3.500 9c2.500-.500 5.500.500 8.500 3"/>',
    'soccer': '<circle cx="12" cy="12" r="9"/><path d="M12 8l3.800 2.800-1.400 4.500H9.600l-1.400-4.500zM12 8V3.200M15.800 10.800l4.700-1.500M14.400 15.300l2.900 4M9.600 15.300l-2.900 4M8.200 10.800L3.500 9.300"/>',
}


@register.simple_tag
def asset(path):
    """Static URL that changes whenever the file does, so phones never show an old design."""
    found = finders.find(path)
    return f'{static(path)}?v={int(os.path.getmtime(found))}' if found else static(path)


def _svg(body):
    return format_html('<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
                       'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>', mark_safe(body))


@register.simple_tag
def icon(name):
    return _svg(ICONS[name])


@register.simple_tag
def sport_icon(sport):
    return _svg(SPORT_ICONS.get(sport.slug) or ICONS.get(sport.icon) or ICONS['ball'])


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
            'show_division': show_division, 'done_label': done_label, 'changed': match.pk in context.get('changed_matches', ()),
            'request': context.get('request'), 'user': context.get('user')}
