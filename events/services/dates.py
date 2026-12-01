"""Which meeting matters today."""
from django.utils import timezone

from ..models import Match


def today():
    return timezone.localdate()


def focus_meeting(meetings):
    """Today's meeting; otherwise the next one; otherwise the most recent.

    With several today, the first that still has matches to play.
    """
    meetings = sorted(meetings, key=lambda m: (m.date, m.start_time, m.number))
    if not meetings:
        return None
    day = today()
    todays = [m for m in meetings if m.date == day]
    if todays:
        open_ids = set(Match.objects.filter(meeting__in=todays, status=Match.SCHEDULED).values_list('meeting_id', flat=True))
        return next((m for m in todays if m.pk in open_ids), todays[-1])
    return next((m for m in meetings if m.date > day), meetings[-1])
