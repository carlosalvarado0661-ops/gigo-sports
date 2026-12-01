"""Moving a match to another date, and cancelling or restoring one."""
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from ..models import Match, Meeting, MeetingPlan, ScoreAudit
from . import scheduling
from .dates import today


class ChangeError(Exception):
    pass


def check_open(match):
    if match.is_done:
        raise ChangeError('This match has a result. Clear the result first.')
    if match.status == Match.CANCELLED:
        raise ChangeError('This match is cancelled. Restore it first.')
    if match.meeting is None:
        raise ChangeError('This match is not part of a schedule.')


def move_targets(match):
    """Other dates of the event. A match players can see only moves to a week they can see."""
    meetings = match.event.meetings.filter(date__gte=today()).exclude(pk=match.meeting_id).exclude(status=Meeting.COMPLETED)
    if match.meeting.is_published:
        meetings = meetings.filter(status=Meeting.PUBLISHED)
    return meetings.order_by('date', 'start_time', 'number')


@transaction.atomic
def move_to_new_date(match, date, start_time, court, user):
    """Create a make-up date holding just this match, visible if the match already was."""
    match = Match.objects.select_for_update().select_related('meeting', 'event').get(pk=match.pk)
    check_open(match)
    old = match.meeting
    if date < today():
        raise ChangeError('Choose today or a later date.')
    if court > old.courts:
        raise ChangeError(f'{old.title} uses {old.courts} court(s).')
    start = datetime.combine(date, start_time)
    end = min(start + timedelta(minutes=max(old.window_minutes, old.slot_minutes)),
              datetime.combine(date, datetime.max.time()).replace(second=0, microsecond=0))
    if end < start + timedelta(minutes=old.slot_minutes):
        raise ChangeError('That is too late in the day for a match.')
    last = match.event.meetings.order_by('-number').values_list('number', flat=True).first() or 0
    meeting = Meeting.objects.create(
        event=match.event, number=last + 1, label=f'Make-up {date:%b} {date.day}', date=date, start_time=start_time,
        end_time=end.time(), courts=old.courts, slot_minutes=old.slot_minutes, rest_minutes=old.rest_minutes,
        status=Meeting.PUBLISHED if old.is_published else Meeting.DRAFT,
        published_at=timezone.now() if old.is_published else None)
    for division in match.event.divisions.all():      # no targets: this date is for moved matches
        MeetingPlan.objects.create(meeting=meeting, division=division, rule='count')
    before = f'{old.title} {scheduling.fmt_time(match.start_time)}'.strip()
    match.meeting = meeting
    scheduling.move_match(match, old, meeting, 0, court)
    match.save()
    clashes = [c for c in scheduling.meeting_conflicts(meeting) if c['hard']]
    if clashes:
        raise ChangeError('; '.join(f"{c['time']} {c['detail']}".strip() for c in clashes[:3]))
    ScoreAudit.objects.create(match=match, user=user, action='moved', old_value=before[:60], new_value=meeting.title[:60])
    return meeting


@transaction.atomic
def cancel(match, user, note=''):
    match = Match.objects.select_for_update().get(pk=match.pk)
    check_open(match)
    if match.stage == Match.PLAYOFF:
        raise ChangeError('A playoff match needs a winner. Record a forfeit instead.')
    match.status, match.cancel_note = Match.CANCELLED, ' '.join(note.split())[:120]
    match.save(update_fields=['status', 'cancel_note'])
    ScoreAudit.objects.create(match=match, user=user, action='cancelled', note=match.cancel_note)
    return match


@transaction.atomic
def restore(match, user):
    """Bring a cancelled match back. Returns False when its old time is taken, leaving it unscheduled."""
    match = Match.objects.select_for_update().select_related('meeting').get(pk=match.pk)
    if match.status != Match.CANCELLED:
        raise ChangeError('This match is not cancelled.')
    if not all(e.is_active for side in 'AB' for e in match.side_entries(side)):
        raise ChangeError('A team in this match has withdrawn.')
    match.status, match.cancel_note = Match.SCHEDULED, ''
    match.save(update_fields=['status', 'cancel_note'])
    fits = match.meeting is None or not any(
        c['hard'] and match.pk in c['match_ids'] for c in scheduling.meeting_conflicts(match.meeting))
    if not fits:
        match.slot_index = match.court = match.start_time = None
        match.save(update_fields=['slot_index', 'court', 'start_time'])
    ScoreAudit.objects.create(match=match, user=user, action='restored')
    return fits
