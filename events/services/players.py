"""Player-facing summaries: live events, open registration, my next match."""
from collections import OrderedDict
from datetime import date

from django.db.models import Q

from ..models import Entry, Event, Match, Meeting
from . import scheduling
from .standings import division_standings


def user_entries(user, active_only=True):
    if not user.is_authenticated:
        return Entry.objects.none()
    qs = Entry.objects.filter(Q(player1=user) | Q(player2=user, partner_status=Entry.CONFIRMED)).select_related(
        'division', 'division__event__sport', 'player1', 'player2')
    if active_only:
        qs = qs.filter(status=Entry.ACTIVE)
    return qs


def user_matches(user, event=None):
    qs = Match.objects.filter(lineup__user=user).exclude(status=Match.CANCELLED).distinct()
    if event is not None:
        qs = qs.filter(event=event)
    return qs.select_related('meeting', 'division', 'a1', 'a2', 'b1', 'b2', 'event').prefetch_related('lineup')


def _sort_key(m):
    d = m.meeting.date if m.meeting else date.max
    return (d, m.start_time is None, m.start_time or 0, m.court or 0)


def next_match_info(user, event):
    """What a player needs: next time, court, partner, opponents — or why not."""
    entries = [e for e in user_entries(user) if e.division.event_id == event.pk]
    if not entries:
        return None
    published = [m for m in user_matches(user, event)
                 if m.status == Match.SCHEDULED and (m.meeting is None or m.meeting.is_published)]
    published.sort(key=_sort_key)
    info = {'entries': entries, 'match': None, 'partner': [], 'opponents': [], 'message': ''}
    if published:
        m = published[0]
        side = m.user_side(user)
        mine = [l for l in m.lineup.all() if l.side == side]
        theirs = [l for l in m.lineup.all() if l.side != side]
        info.update(match=m, partner=[l.name for l in mine if l.user_id != user.pk],
                    opponents=[l.name for l in theirs])
        # Byes in the same meeting before this match
        return info
    drafts = Meeting.objects.filter(event=event, status=Meeting.DRAFT).exists()
    upcoming_published = Meeting.objects.filter(event=event, status=Meeting.PUBLISHED).exists()
    if upcoming_published:
        info['message'] = ("You have a bye — no matches for you in the published schedule. "
                           "Check back when the next week is published.")
    elif drafts or not event.meetings.exists():
        info['message'] = 'The schedule is not published yet. Your matches will appear here when the director publishes it.'
    else:
        info['message'] = 'No upcoming matches.'
    return info


def meeting_byes(user, meeting):
    """Slot times where the user sits out inside a published meeting."""
    times = []
    mine = set(Match.objects.filter(meeting=meeting, lineup__user=user).values_list('slot_index', flat=True))
    used = set(Match.objects.filter(meeting=meeting).exclude(slot_index__isnull=True)
               .values_list('slot_index', flat=True))
    for s in sorted(used):
        if s not in mine:
            times.append(meeting.slot_time(s))
    return times


def live_events(request, sport):
    from ..permissions import can_view
    out = []
    for event in Event.objects.filter(sport=sport, status=Event.STATUS_LIVE).order_by('start_date'):
        if not can_view(request, event) or (event.visibility != Event.VIS_PUBLIC
                                            and not _is_in(request.user, event)):
            continue
        meeting = (event.meetings.filter(status__in=[Meeting.PUBLISHED, Meeting.COMPLETED])
                   .order_by('-date', '-number').first())
        slot, matches = scheduling.current_round(meeting) if meeting else (None, [])
        leaders = []
        for d in event.divisions.all():
            rows = division_standings(d)[:3]
            if rows and any(r.played for r in rows):
                leaders.append((d, rows))
        out.append({'event': event, 'meeting': meeting, 'slot': slot,
                    'time': meeting.slot_time(slot) if meeting and slot is not None else None,
                    'matches': matches, 'leaders': leaders})
    return out


def _is_in(user, event):
    from ..permissions import can_keep_score, is_participant
    return can_keep_score(user, event) or is_participant(user, event)


def open_for_registration(sport):
    """Public events with open divisions, grouped by start date."""
    groups = OrderedDict()
    qs = (Event.objects.filter(sport=sport, visibility=Event.VIS_PUBLIC, registration_status=Event.REG_OPEN,
                               status__in=[Event.STATUS_UPCOMING, Event.STATUS_LIVE])
          .order_by('start_date', 'name').prefetch_related('divisions', 'meetings'))
    for event in qs:
        first = event.meetings.order_by('date', 'start_time').first()
        divisions = list(event.divisions.all())
        groups.setdefault(event.start_date, []).append({'event': event, 'divisions': divisions,
                                                        'first_meeting': first})
    return groups


def my_events(user, sport=None):
    """The player's events (in one sport, or all), the soonest next match first."""
    seen = OrderedDict()
    for e in user_entries(user):
        if sport is not None and e.division.event.sport_id != sport.pk:
            continue
        seen.setdefault(e.division.event_id, e.division.event)
    rows = []
    for event in seen.values():
        info = next_match_info(user, event)
        rows.append({'event': event, 'info': info})
    rows.sort(key=lambda r: (r['info']['match'] is None,
                             _sort_key(r['info']['match']) if r['info']['match'] else (date.max,)))
    return rows
