"""Player-facing summaries: live events, open registration, my next match."""
from collections import OrderedDict
from datetime import date

from django.db.models import Prefetch, Q

from ..models import Division, Entry, Event, Match, Meeting
from . import scheduling
from .dates import focus_meeting, today
from .standings import division_standings


def user_entries(user, active_only=True):
    if not user.is_authenticated:
        return Entry.objects.none()
    qs = Entry.objects.filter(Q(player1=user) | Q(player2=user, partner_status=Entry.CONFIRMED)).select_related(
        'division', 'division__event__sport', 'player1__player', 'player2__player')
    if active_only:
        qs = qs.filter(status=Entry.ACTIVE)
    return qs


def user_matches(user, event=None, cancelled=False):
    qs = Match.objects.filter(lineup__user=user).distinct()
    if not cancelled:
        qs = qs.exclude(status=Match.CANCELLED)
    if event is not None:
        qs = qs.filter(event=event)
    return qs.with_names()


def _sort_key(m):
    d = m.meeting.date if m.meeting else date.max
    return (d, m.start_time is None, m.start_time or 0, m.court or 0)


def next_match_info(user, event):
    """What a player needs: next time, court, partner, opponents — or why not.

    Only matches from today on can be next. Older ones without a result are
    counted as overdue, and published weeks the player sits out are byes.
    """
    entries = [e for e in user_entries(user) if e.division.event_id == event.pk]
    if not entries:
        return None
    day = today()
    everything = list(user_matches(user, event, cancelled=True))
    waiting = [m for m in everything
               if m.status == Match.SCHEDULED and (m.meeting is None or m.meeting.is_published)]
    upcoming = sorted((m for m in waiting if m.meeting is None or m.meeting.date >= day), key=_sort_key)
    info = {'entries': entries, 'match': None, 'partner': [], 'opponents': [], 'message': '',
            'overdue': len(waiting) - len(upcoming), 'byes': [],
            'cancelled': sorted((m for m in everything if m.status == Match.CANCELLED and m.meeting
                                 and m.meeting.is_published and m.meeting.date >= day), key=_sort_key)}
    playing_in = {m.meeting_id for m in everything}
    divisions = {e.division_id for e in entries}
    for meeting in event.meetings.filter(status=Meeting.PUBLISHED, date__gte=day).order_by('date', 'number'):
        if upcoming and upcoming[0].meeting and meeting.date >= upcoming[0].meeting.date:
            break
        if meeting.pk not in playing_in and meeting.matches.filter(
                division__in=divisions).exclude(status=Match.CANCELLED).exists():
            info['byes'].append(meeting)
    if upcoming:
        m = upcoming[0]
        side = m.user_side(user)
        mine = [l for l in m.lineup.all() if l.side == side]
        theirs = [l for l in m.lineup.all() if l.side != side]
        info.update(match=m, partner=[l.name for l in mine if l.user_id != user.pk],
                    opponents=[l.name for l in theirs])
        later = upcoming[1:] + [c for c in info['cancelled'] if _sort_key(c) > _sort_key(m)]
        info['later'] = [{'m': x, 'opponents': ' & '.join(l.name for l in x.lineup.all() if l.side != x.user_side(user))}
                         for x in sorted(later, key=_sort_key)]
        return info
    if event.status == Event.STATUS_COMPLETED or event.has_ended:
        info['message'] = 'This event has finished.'
    elif info['byes']:
        when = ', '.join(f"{b.title} ({b.date:%b} {b.date.day})" for b in info['byes'])
        info['message'] = f'You have a bye in {when}. Your next match will appear when its schedule is published.'
    elif event.meetings.filter(status=Meeting.DRAFT, date__gte=day).exists() or not event.meetings.exists():
        info['message'] = ('Your next matches are not published yet.' if playing_in & _published_ids(event) else
                           'The schedule is not published yet. Your matches will appear here when the director publishes it.')
    else:
        info['message'] = 'You have no more matches scheduled.'
    return info


def _published_ids(event):
    return set(event.meetings.exclude(status=Meeting.DRAFT).values_list('pk', flat=True))


def meeting_byes(user, meeting):
    """Slot times where the user sits out inside a published meeting."""
    times = []
    mine = set(Match.objects.filter(meeting=meeting, lineup__user=user).values_list('slot_index', flat=True))
    used = set(Match.objects.filter(meeting=meeting).exclude(slot_index__isnull=True).exclude(status=Match.CANCELLED)
               .values_list('slot_index', flat=True))
    for s in sorted(used):
        if s not in mine:
            times.append(meeting.slot_time(s))
    return times


def live_events(request, sport, area=None):
    """Live events: public ones in the visitor's area, and the visitor's own anywhere."""
    from ..permissions import can_view
    out = []
    for event in (Event.objects.filter(sport=sport, status=Event.STATUS_LIVE).order_by('start_date')
                  .select_related('host_club', 'city').prefetch_related('meetings', 'divisions')):
        if not event.is_live_now or not can_view(request, event):
            continue
        public_here = event.visibility == Event.VIS_PUBLIC and (area is None or area.is_all or event.city_id == area.city.pk)
        if not public_here and not _is_in(request.user, event):
            continue
        meeting = focus_meeting([m for m in event.meetings.all() if m.is_published])
        is_today = bool(meeting and meeting.date == today())
        slot, matches = scheduling.current_round(meeting) if is_today else (None, [])
        leaders = []
        for d in event.divisions.all():
            rows = division_standings(d)[:3]
            if rows and any(r.played for r in rows):
                leaders.append((d, rows))
        out.append({'event': event, 'meeting': meeting, 'is_today': is_today,
                    'upcoming': bool(meeting and meeting.date > today()), 'slot': slot,
                    'time': meeting.slot_time(slot) if meeting and slot is not None else None,
                    'matches': matches, 'leaders': leaders})
    return out


def _is_in(user, event):
    from ..permissions import can_keep_score, is_participant
    return can_keep_score(user, event) or is_participant(user, event)


def open_for_registration(sport, area=None):
    """Public events taking registrations, earliest first; only those whose venue is in ``area`` when given."""
    qs = (Event.objects.filter(sport=sport, visibility=Event.VIS_PUBLIC, registration_status=Event.REG_OPEN,
                               status__in=[Event.STATUS_UPCOMING, Event.STATUS_LIVE])
          .order_by('start_date', 'name').select_related('sport', 'host_club', 'city')
          .prefetch_related(Prefetch('divisions', queryset=Division.objects.with_spots()), 'meetings'))
    if area is not None:
        qs = area.filter(qs)
    return [event for event in qs if event.is_registration_open]      # not those whose last day has passed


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
