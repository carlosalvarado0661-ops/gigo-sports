from django import template

register = template.Library()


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
def match_card(context, match, show_score_link=False, show_meta=True):
    return {'m': match, 'show_score_link': show_score_link, 'show_meta': show_meta,
            'request': context.get('request'), 'user': context.get('user')}
