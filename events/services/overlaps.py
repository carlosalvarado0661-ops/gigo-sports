"""Double-booking checks that look beyond a single meeting.

Within one event, courts, teams and players may never overlap, even in two
meetings on the same day. Other events belong to other schedules (often other
organizers or other clubs), so a clash there is only a warning.

Two events share courts when they are played at the same venue in the same
city, whichever club hosts them: clubs can share a facility. The warning names
the other event only when the same director runs it; otherwise it says
"another event", so no other club's event, private or not, is revealed.
"""
from collections import defaultdict

from django.db.models import Q

from users.models import display_name_for

from ..models import Match, Meeting

PUBLISHED = (Meeting.PUBLISHED, Meeting.COMPLETED)
RELATED = ('meeting__event', 'event', 'division', 'a1', 'a2', 'b1', 'b2')


def entry_keys(entry) -> set:
    """Conflict keys: the entry, each account in it, and any guest partner by name."""
    keys = {f'e{entry.pk}', f'u{entry.player1_id}'}
    if entry.player2_id:
        keys.add(f'u{entry.player2_id}')
    elif entry.player2_name:
        keys.add('g' + ' '.join(entry.player2_name.split()).casefold())
    return keys


def match_keys(match) -> frozenset:
    keys = set()
    for e in (match.a1, match.a2, match.b1, match.b2):
        if e is not None:
            keys |= entry_keys(e)
    return frozenset(keys)


def certain(keys) -> set:
    """Guests share names with other people, so a guest match alone is only a warning."""
    return {k for k in keys if not k.startswith('g')}


def slot_span(meeting, slot):
    """Minutes after midnight that a slot occupies."""
    start = meeting.start_time.hour * 60 + meeting.start_time.minute + slot * meeting.slot_minutes
    return start, start + meeting.slot_minutes


def span(match):
    return slot_span(match.meeting, match.slot_index)


def overlaps(a, b) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _placed():
    return (Match.objects.filter(slot_index__isnull=False, meeting__isnull=False).exclude(status=Match.CANCELLED)
            .select_related(*RELATED))


def same_event_matches(meeting):
    return list(_placed().filter(event_id=meeting.event_id, meeting__date=meeting.date).exclude(meeting=meeting))


def other_event_matches(meeting, user_ids):
    event = meeting.event
    return list(_placed().filter(meeting__date=meeting.date, meeting__status__in=PUBLISHED).exclude(event=event)
                .filter(Q(lineup__user_id__in=user_ids) | same_courts(event)).distinct())


def same_courts(event):
    """Events played on the same courts: same venue in the same city. Without a venue city
    (events not yet reviewed) only the same director's events at that venue are compared."""
    where = Q(event__venue__iexact=event.venue)
    return where & (Q(event__city_id=event.city_id) if event.city_id else Q(event__director_id=event.director_id))


def shares_courts(event, other):
    if event.venue.casefold() != other.venue.casefold():
        return False
    return other.city_id == event.city_id if event.city_id else other.director_id == event.director_id


def _user_ids(keys):
    return {int(k[1:]) for k in keys if k.startswith('u')}


def _event_label(event, other):
    """The other event's name only when the same director runs it; never another club's or a private event's."""
    return other.name if other.director_id == event.director_id else 'another event'


def cross_meeting_conflicts(meeting, matches) -> list[dict]:
    """Clashes between this meeting's placed matches and other meetings that day."""
    mine = [(m, match_keys(m), slot_span(meeting, m.slot_index)) for m in matches if m.slot_index is not None]
    if not mine:
        return []
    out = []

    def add(m, kind, hard, detail, other=''):
        out.append({'kind': kind, 'hard': hard, 'match_ids': [m.pk], 'detail': detail,
                    'slot': m.slot_index, 'matches': [str(m)] + ([other] if other else [])})

    for o in same_event_matches(meeting):
        o_keys, o_span = match_keys(o), span(o)
        for m, keys, sp in mine:
            if (m.is_done and o.is_done) or not overlaps(sp, o_span):
                continue
            label = f'{o} ({o.meeting.title})'
            shared = keys & o_keys
            if certain(shared):
                add(m, 'overlap', True, f'same participant also plays in {o.meeting.title}', label)
            elif shared:
                add(m, 'guest', False, f'a guest with the same name also plays in {o.meeting.title}', label)
            if m.court is not None and m.court == o.court:
                add(m, 'court', True, f'court {m.court} is also used by {o.meeting.title}', label)

    everyone = set().union(*(k for _, k, _ in mine))
    for o in other_event_matches(meeting, _user_ids(everyone)):
        o_people, o_span = {k for k in match_keys(o) if k.startswith('u')}, span(o)
        for m, keys, sp in mine:
            if (m.is_done and o.is_done) or not overlaps(sp, o_span):
                continue
            where = _event_label(meeting.event, o.event)
            if keys & o_people:
                add(m, 'other_event', False, f'a player is also scheduled in {where} at this time')
            if m.court is not None and m.court == o.court and shares_courts(meeting.event, o.event):
                add(m, 'other_event', False, f'{where} also uses court {m.court} at {meeting.event.venue}')
    unique = {}
    for c in out:
        unique.setdefault((c['kind'], c['detail'], tuple(c['match_ids'])), c)
    return list(unique.values())


def blocked_slots(meeting, keys, slots=None):
    """What the generator must (or should) avoid in each slot of this meeting.

    Returns (must_keys, must_courts, should_keys), each {slot: set}.
    """
    must, courts, should = defaultdict(set), defaultdict(set), defaultdict(set)
    spans = [slot_span(meeting, s) for s in range(slots or meeting.slot_count)]

    def mark(o, target, with_court):
        o_span, o_keys = span(o), match_keys(o)
        for s, sp in enumerate(spans):
            if overlaps(sp, o_span):
                target[s] |= o_keys if with_court else {k for k in o_keys if k.startswith('u')}
                if with_court and o.court:
                    courts[s].add(o.court)

    for o in same_event_matches(meeting):
        mark(o, must, True)
    for o in other_event_matches(meeting, _user_ids(keys)):
        mark(o, should, False)
    return must, courts, should


def member_clashes(matches, user) -> list[dict]:
    """Would adding ``user`` to these unplayed matches double-book them?"""
    if user is None:
        return []
    matches = [m for m in matches if m.meeting_id and m.slot_index is not None]
    theirs = list(_placed().filter(lineup__user=user, status=Match.SCHEDULED,
                                   meeting__date__in={m.meeting.date for m in matches})
                  .exclude(pk__in=[m.pk for m in matches]).distinct())
    out = []
    for m in matches:
        for o in theirs:
            if o.meeting.date != m.meeting.date or not overlaps(span(m), span(o)):
                continue
            same = o.event_id == m.event_id
            if not same and o.meeting.status not in PUBLISHED:
                continue
            where = o.division.name if same else _event_label(m.event, o.event)
            out.append({'hard': same, 'match': m,
                        'text': f'{display_name_for(user)} already plays in {where} at that time: {m}'})
    return out
