"""In-app alerts when someone's match changes.

``watch`` compares the schedule players could see before and after a change, so
every way of changing it (edit, move, cancel, preview, withdrawal, bracket…)
gives the same alerts, and a change that was refused gives none.

Guest partners have no account, so they cannot be alerted.
"""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, time, timedelta
from functools import wraps

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import Alert, Event, Match, Meeting
from .dates import today
from .scheduling import fmt_time

KEEP = timedelta(days=90)
GROUP_OVER = 2          # more changes than this in one week become one alert


@dataclass(frozen=True)
class Seen:
    """What players could see of one match."""
    status: str
    meeting: int | None
    title: str
    date: date | None
    start: time | None
    court: int | None
    sides: tuple            # ((user ids, names), (user ids, names))
    playoff: bool
    note: str

    @property
    def when(self):
        if self.date is None:
            return 'a time to be decided'
        day = f'{self.date:%a, %b} {self.date.day}'
        if self.start is None:
            return f'{day}, time to be decided'
        return f'{day}, {fmt_time(self.start)}' + (f', Court {self.court}' if self.court else '')

    @property
    def place(self):
        return self.date, self.start, self.court

    def side_of(self, user_id):
        return next((i for i, (ids, _) in enumerate(self.sides) if user_id in ids), None)

    def rivals(self, user_id):
        side = self.side_of(user_id)
        return ' & '.join(self.sides[1 - side][1]) if side is not None else ''

    def against(self, user_id):
        names = self.rivals(user_id)
        return f'match against {names}' if names else 'playoff match' if self.playoff else 'match'


def snapshot(event):
    """(matches players can see, weeks they can see), or nothing while the event is a draft."""
    if Event.objects.filter(pk=event.pk, status=Event.STATUS_DRAFT).exists():
        return {}, set()
    out = {}
    visible = Q(stage=Match.PLAYOFF) | Q(meeting__status__in=(Meeting.PUBLISHED, Meeting.COMPLETED))
    for m in Match.objects.filter(visible, event_id=event.pk).with_names():
        sides = tuple((frozenset(l.user_id for l in m.lineup.all() if l.side == s and l.user_id),
                       tuple(l.name for l in m.lineup.all() if l.side == s)) for s in 'AB')
        out[m.pk] = Seen(m.status, m.meeting_id, m.meeting.title if m.meeting else 'Playoffs',
                         m.meeting.date if m.meeting else None, m.start_time, m.court, sides,
                         m.stage == Match.PLAYOFF, m.cancel_note)
    weeks = set(event.meetings.filter(status__in=(Meeting.PUBLISHED, Meeting.COMPLETED)).values_list('pk', flat=True))
    return out, weeks


def _change(before, after, user_id, was_visible, is_visible):
    """(kind, sentence) for one person and one match, or None when nothing they need to know changed."""
    b = before if before and before.side_of(user_id) is not None else None
    a = after if after and after.side_of(user_id) is not None else None
    if b is None and a is None:
        return None
    if b is None:
        if a.status != Match.SCHEDULED:
            return None
        if not was_visible:
            return 'published', ''
        return 'new', f'New {a.against(user_id)}: {a.when}.'
    if a is None:
        if b.status != Match.SCHEDULED:
            return None
        if after is None and not is_visible:
            return 'hidden', ''
        return 'removed', f'Your {b.against(user_id)} ({b.when}) was removed from your schedule.'
    if b.status == Match.SCHEDULED and a.status == Match.CANCELLED:
        return 'cancelled', f"Cancelled: your {a.against(user_id)} ({b.when}).{' ' + a.note if a.note else ''}"
    if b.status == Match.SCHEDULED and a.status == Match.FORFEIT:
        return 'cancelled', f'Your {a.against(user_id)} ({b.when}) will not be played: forfeit.'
    if b.status == Match.CANCELLED and a.status == Match.SCHEDULED:
        return 'new', f'Back on: your {a.against(user_id)}, {a.when}.'
    if not (b.status == a.status == Match.SCHEDULED):
        return None
    if b.place != a.place:
        return 'moved', f'Moved: your {a.against(user_id)} is now {a.when}. It was {b.when}.'
    if b.rivals(user_id) != a.rivals(user_id):
        return 'lineup', f'Your match on {a.when} is now against {a.rivals(user_id) or "opponents to be decided"}.'
    if b.sides[b.side_of(user_id)][1] != a.sides[a.side_of(user_id)][1]:
        return 'lineup', f'Your team changed for your {a.against(user_id)} ({a.when}).'
    return None


def _first(items):
    coming = sorted((a for _, _, _, a in items if a and a.status == Match.SCHEDULED),
                    key=lambda a: (a.date or date.max, a.start or time.max))
    return coming[0] if coming else None


def compare(event, before, after, actor=None):
    """Create the alerts for everything that differs. Returns how many."""
    (old, old_weeks), (new, new_weeks) = before, after
    day = today()
    changes = defaultdict(list)          # (user, week) -> [(kind, text, match id, what they see now)]
    for pk in old.keys() | new.keys():
        b, a = old.get(pk), new.get(pk)
        if b == a or all(s is None or (s.date and s.date < day) for s in (b, a)):
            continue
        for user_id in {u for s in (b, a) if s for ids, _ in s.sides for u in ids}:
            if actor is not None and user_id == actor.pk:
                continue                 # they made the change themselves
            week = (a or b).meeting
            found = _change(b, a, user_id, b is not None or week is None or week in old_weeks,
                            a is not None or week is None or week in new_weeks)
            if found:
                changes[user_id, week].append((*found, pk, a))

    alerts = []
    for (user_id, week), items in changes.items():
        def add(kind, text, match_id=None):
            alerts.append(Alert(user_id=user_id, event=event, kind=kind, text=text[:300],
                                match_id=match_id if match_id in new else None))
        title = next((s.title for _, _, pk, _ in items for s in (new.get(pk), old.get(pk)) if s), '')
        published = [i for i in items if i[0] == 'published']
        hidden = [i for i in items if i[0] == 'hidden']
        others = [i for i in items if i[0] not in ('published', 'hidden')]
        if published:
            first, n = _first(published), len(published)
            add('published', f"{title} schedule is out: you play {n} match{'es' if n != 1 else ''}. First: {first.when}.")
        if hidden:
            add('hidden', f'{title} is being changed and is hidden for now.')
        if len(others) > GROUP_OVER:
            first = _first(others)
            add('moved', f'{title} changed: {len(others)} of your matches are different.'
                + (f' Your next one is {first.when}.' if first else ''))
        else:
            for kind, text, pk, _ in others:
                add(kind, text, pk)
    if alerts:
        # An older unread alert about the same match would now be wrong.
        for x in alerts:
            if x.match_id:
                Alert.objects.filter(user_id=x.user_id, match_id=x.match_id, read_at=None).delete()
        Alert.objects.filter(created_at__lt=timezone.now() - KEEP).delete()
        Alert.objects.bulk_create(alerts)
    return len(alerts)


@contextmanager
def watch(event, actor=None):
    """Alert people about any schedule change made inside. A failure undoes everything together."""
    with transaction.atomic():
        before = snapshot(event)
        yield
        compare(event, before, snapshot(event), actor)


def alerting(view):
    """For organizer views (after ``manager_required``): watch the event during a POST."""
    @wraps(view)
    def wrapper(request, event, *args, **kwargs):
        if request.method != 'POST':
            return view(request, event, *args, **kwargs)
        with watch(event, request.user):
            return view(request, event, *args, **kwargs)
    return wrapper


def unread(user):
    return Alert.objects.filter(user=user, read_at=None).select_related('event').order_by('-created_at', '-pk')
