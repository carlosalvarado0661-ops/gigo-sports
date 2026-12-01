"""Changing a week that players can already see.

New settings and a new schedule are worked out inside a transaction that is
always rolled back, then kept as a proposal. Players keep seeing the current
schedule until the director publishes the proposal.
"""
import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from ..models import Match, Meeting
from . import review, scheduling
from .lineups import snapshot_lineup

SETTINGS = ('label', 'date', 'start_time', 'end_time', 'courts', 'slot_minutes', 'rest_minutes')
PLAN = ('rule', 'matches_per_entry', 'total_matches', 'target_choice', 'choice_basis', 'rematch_policy')
SIDES = ('a1_id', 'a2_id', 'b1_id', 'b2_id')


class ProposalError(Exception):
    pass


class _Rollback(Exception):
    pass


def _plain(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def _settings(meeting):
    return _plain({f: getattr(meeting, f) for f in SETTINGS})


def _plans(meeting):
    return {str(p.pk): {**{f: getattr(p, f) for f in PLAN}, 'absent': sorted(p.absent.values_list('pk', flat=True))}
            for p in meeting.plans.all()}


def fingerprint(meeting):
    """Changes whenever anything the proposal was based on changes."""
    matches = list(meeting.matches.order_by('pk').values_list(
        'pk', 'status', 'slot_index', 'court', *SIDES, 'score_a', 'score_b', 'forfeit_winner'))
    entries = [list(p.division.active_entries().order_by('pk').values_list('pk', 'player1', 'player2', 'player2_name'))
               for p in meeting.plans.select_related('division').order_by('pk')]
    raw = json.dumps([_settings(meeting), _plans(meeting), matches, entries], cls=DjangoJSONEncoder, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def propose(meeting, save=None):
    """Work out a new schedule without showing it to anyone. ``save`` applies form changes."""
    proposal = None
    base = fingerprint(Meeting.objects.get(pk=meeting.pk))
    try:
        with transaction.atomic():
            if save:
                save()
            trial = Meeting.objects.get(pk=meeting.pk)
            report = scheduling.generate_meeting(trial)
            conflicts = scheduling.meeting_conflicts(trial)
            blocking = [f"{c['time']} {c['detail']}: {' / '.join(c['matches'])}".strip()
                        for c in conflicts if c['hard']]
            # A division with too few teams is listed as a warning: it must not stop the others.
            blocking += [f"{b['division']}: {b['reason']}" for b in report['blocked'] if not b['too_few']]
            pool = trial.matches.filter(stage=Match.POOL, status=Match.SCHEDULED)
            proposal = {
                'base': base, 'settings': _settings(trial), 'plans': _plans(trial), 'report': _plain(report),
                'review': review.review(trial, conflicts=conflicts),
                'blocking': blocking, 'created_at': timezone.now().isoformat(),
                'matches': [{'division_id': m.division_id, 'slot_index': m.slot_index, 'court': m.court,
                             **{s: getattr(m, s) for s in SIDES},
                             'label': str(m), 'time': scheduling.fmt_time(m.start_time)}
                            for m in pool.order_by('slot_index', 'court', 'pk').select_related('a1', 'a2', 'b1', 'b2', 'division')],
            }
            raise _Rollback
    except _Rollback:
        pass
    Meeting.objects.filter(pk=meeting.pk).update(proposal=proposal)
    return proposal


def discard(meeting):
    Meeting.objects.filter(pk=meeting.pk).update(proposal=None)


def _pairing(division_id, a1, a2, b1, b2):
    return division_id, frozenset((frozenset(x for x in (a1, a2) if x), frozenset(x for x in (b1, b2) if x)))


@transaction.atomic
def publish(meeting, confirmed=''):
    """Replace the unplayed matches with the proposal, in one step."""
    meeting = Meeting.objects.select_for_update().get(pk=meeting.pk)
    proposal = meeting.proposal
    if not proposal:
        raise ProposalError('There is no proposed schedule to publish.')
    if proposal['blocking']:
        raise ProposalError('Fix the problems in the proposed schedule first.')
    check = proposal.get('review') or {}
    if check.get('warnings') and confirmed != check['digest']:
        raise ProposalError('Read the publish check below and tick the box to publish anyway.')
    if not proposal['matches'] and not meeting.matches.filter(status__in=Match.DONE_STATUSES).exists():
        raise ProposalError('The proposed schedule has no matches.')
    if proposal['base'] != fingerprint(meeting):
        raise ProposalError('Results, the roster or settings changed since this was prepared. Preview it again.')
    old = Meeting.objects.get(pk=meeting.pk)
    for f, value in proposal['settings'].items():
        setattr(meeting, f, Meeting._meta.get_field(f).to_python(value))
    meeting.report, meeting.proposal = proposal['report'], None
    meeting.status, meeting.published_at = Meeting.PUBLISHED, timezone.now()
    meeting.save()
    for plan in meeting.plans.all():
        values = proposal['plans'].get(str(plan.pk))
        if values:
            for f in PLAN:
                if f in values:
                    setattr(plan, f, values[f])
            plan.save()
            plan.absent.set(values['absent'])

    reusable = {}
    for m in meeting.matches.filter(stage=Match.POOL, status=Match.SCHEDULED):
        reusable.setdefault(_pairing(m.division_id, *(getattr(m, s) for s in SIDES)), []).append(m)
    meeting.matches.filter(stage=Match.POOL, status=Match.CANCELLED).delete()
    for row in proposal['matches']:
        same = reusable.get(_pairing(row['division_id'], *(row[s] for s in SIDES)))
        if same:                      # keep the match (and its link); mark it if it moved
            m = same.pop(0)
            scheduling.move_match(m, old, meeting, row['slot_index'], row['court'])
            m.save()
        else:
            m = Match(event=meeting.event, division_id=row['division_id'], meeting=meeting, slot_index=row['slot_index'],
                      court=row['court'], start_time=meeting.slot_time(row['slot_index']), **{s: row[s] for s in SIDES})
            m.save()
            snapshot_lineup(m)
    Match.objects.filter(pk__in=[m.pk for left in reusable.values() for m in left]).delete()
    scheduling.sync_times(meeting, old, stage=Match.PLAYOFF)      # same slot, possibly a new time
    if any(c['hard'] for c in scheduling.meeting_conflicts(meeting)):
        raise ProposalError('Another meeting changed and now clashes with this schedule. Preview it again.')
    return meeting
