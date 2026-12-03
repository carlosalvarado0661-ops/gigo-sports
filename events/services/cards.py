"""What an event listing card shows.

An event can hold many divisions and many matches, so a card never shows a
match time: only the event's date, the start time of that day's published session, and
whether its schedule is published. The real times, courts and opponents are on
the event's Schedule and My schedule. A card also names the host club and the
venue with its city: a club can host an event at another facility.
"""
from itertools import groupby

from ..models import Event
from .dates import today
from .players import user_entries


def listing_date(event, day):
    """The day a card is listed under: the start date, or the next date of an event already under way."""
    if event.start_date < day:
        coming = event.next_meeting
        if coming and coming.date >= day:
            return coming.date
    return event.start_date


def schedule_status(event, day):
    """(state, label) from published weeks only; drafts stay private."""
    if event.status == Event.STATUS_COMPLETED or (event.has_ended and not event.is_live_now):
        return 'done', 'Event finished'
    published = sorted((m for m in event.meetings.all() if m.is_published), key=lambda m: (m.date, m.start_time))
    coming = next((m for m in published if m.date >= day), None)
    if coming is None:
        return ('pending', 'Next schedule not published yet') if published else ('pending', 'Schedule not published yet')
    if coming.date == day and event.status == Event.STATUS_LIVE:
        return 'ready', f'{coming.title} is today'
    if event.is_league or len(published) > 1:
        return 'ready', f'{coming.title} schedule published'
    return 'ready', 'Schedule published'


def build(events, user, day=None):
    """One dict per event, ready for events/partials/event_card.html."""
    day = day or today()
    joined = set(user_entries(user).values_list('division_id', flat=True)) if user.is_authenticated else set()
    out = []
    for event in events:
        is_open = event.is_registration_open
        state, label = schedule_status(event, day)
        divisions = []
        for d in event.divisions.all():
            action = 'mine' if d.pk in joined else 'join' if is_open and d.spots_remaining else 'full' if is_open else 'closed'
            divisions.append({'d': d, 'action': action, 'level': d.availability if is_open else 'closed',
                              'label': d.spots_label if is_open else d.joined_label})
        listed = listing_date(event, day)
        session = next((m for m in sorted(event.meetings.all(), key=lambda m: m.start_time)
                        if m.date == listed and m.is_published), None)      # drafts stay private
        out.append({'event': event, 'divisions': divisions, 'is_open': is_open, 'schedule': state,
                    'schedule_label': label, 'date': listed, 'starts': session.start_time if session else None,
                    'live': event.is_live_now})
    return out


def by_date(cards, newest_first=False, day=None):
    """Date groups in order. ``started`` marks a date already gone in a list of current events."""
    day = day or today()
    cards = sorted(cards, key=lambda c: c['event'].name.casefold())
    cards.sort(key=lambda c: c['date'], reverse=newest_first)
    return [{'date': date, 'items': list(items), 'started': date < day, 'this_year': date.year == day.year}
            for date, items in groupby(cards, key=lambda c: c['date'])]
