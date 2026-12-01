"""What a director should know before players see a meeting.

Always worked out from the matches as they are now, never from the last
generation, so manual edits count. Clashes block publishing; everything here
only needs the director to confirm.
"""
import hashlib
import json
from collections import Counter
from itertools import combinations

from ..models import Match
from . import scheduling


class NeedsConfirmation(Exception):
    pass


def _times(n):
    return 'twice' if n == 2 else f'{n} times'


def _wanted(entries, counts, target, season):
    """Give the higher targets to whoever is closest to them already."""
    dist = {int(k): v for k, v in (target.get('distribution') or {}).items()}
    if not dist and target.get('max_per'):
        dist = {target['max_per']: len(entries)}
    values = [n for n in sorted(dist, reverse=True) for _ in range(dist[n])]
    ordered = sorted(entries, key=lambda e: (-counts[e.pk], season.get(e.pk, 0), e.spot, e.pk))
    return {e.pk: n for e, n in zip(ordered, values)}


def _pairs(match, scramble):
    """Who meets whom: opponents for teams, partners in a scramble."""
    if scramble:
        for side in 'AB':
            yield from (frozenset(p) for p in combinations(match.side_entry_ids(side), 2))
    else:
        for a in match.side_entry_ids('A'):
            for b in match.side_entry_ids('B'):
                yield frozenset((a, b))


def _division(plan, analysis, matches):
    division, target, ready = plan.division, analysis['target'], analysis['target'].get('ready')
    roster = plan.roster()
    names = {e.pk: e.name for m in matches for side in 'AB' for e in m.side_entries(side)}
    names.update({e.pk: e.name for e in roster})
    placed = [m for m in matches if m.slot_index is not None or m.is_done]
    counts = Counter(pk for m in placed for pk in m.entry_ids())
    wanted = _wanted(roster, counts, target, scheduling.season_counts(division, plan.meeting)) if ready else {}
    out = {'division': division.name, 'unit': division.unit, 'scheduled_total': len(placed),
           'requested_total': target.get('total') if ready else None, 'unplaced': len(matches) - len(placed),
           'ready': bool(ready), 'summary': target.get('summary') or '', 'warnings': [], 'info': [],
           'entries': [{'name': e.name, 'requested': wanted.get(e.pk) if ready else None,
                        'scheduled': counts[e.pk]} for e in roster]}
    warn = out['warnings'].append
    if not roster and not matches:
        return out
    if len(roster) < division.per_match and not matches:
        warn(f'not enough {division.unit}s to play ({len(roster)} available).')
        return out
    if not matches:
        warn('has no matches.')
    elif not ready:
        warn(f"targets need attention: {target.get('summary') or 'not set'}")
    else:
        if len(placed) != target['total']:
            warn(f"{len(placed)} of {target['total']} matches scheduled.")
        for label, short in (('Too few', True), ('Too many', False)):
            off = [f'{e.name} ({counts[e.pk]} of {wanted.get(e.pk, 0)})' for e in roster
                   if (counts[e.pk] < wanted.get(e.pk, 0) if short else counts[e.pk] > wanted.get(e.pk, 0))]
            if off:
                warn(f"{label} matches: {', '.join(off)}.")
    here = {e.pk for e in roster}
    away = sorted({names[pk] for m in matches if m.status == Match.SCHEDULED for pk in m.entry_ids() if pk not in here})
    if away:
        warn(f"not attending but scheduled: {', '.join(away)}.")

    met = Counter(p for m in matches for p in _pairs(m, division.is_scramble))
    allowed = 2 if analysis['rule'] == 'rr2' else 1
    verb = 'partner' if division.is_scramble else 'vs'

    def label(pair):
        return f' {verb} '.join(sorted(names[p] for p in pair))
    repeats = sorted(f'{label(p)} ({_times(n)})' for p, n in met.items() if n > allowed)
    if repeats:
        say = out['info'].append if plan.rematch_policy == 'allow' else warn
        say(f"Repeated this meeting: {', '.join(repeats)}.")
    if analysis['rule'] == 'count':
        opponents, partners = scheduling.pair_history(division, plan.meeting)
        history = partners if division.is_scramble else opponents
        before = sorted(label(p) for p in met if history.get(p))
        if before:
            say = warn if plan.rematch_policy == 'avoid_league' else out['info'].append
            say(f"Also in another week: {', '.join(before)}.")
    scheduled_pairs = {p for m in matches for p in _pairs(m, False)}
    missing = [str(rp) + ('' if {rp.entry_a_id, rp.entry_b_id} <= here else ' (not attending)') for rp in plan.requested.select_related('entry_a', 'entry_b')
               if frozenset((rp.entry_a_id, rp.entry_b_id)) not in scheduled_pairs]
    if missing and not division.is_scramble:
        warn(f"requested but not scheduled: {', '.join(missing)}.")
    return out


def review(meeting, analysis=None, conflicts=None):
    analysis = analysis or scheduling.analyze_meeting(meeting)
    conflicts = scheduling.meeting_conflicts(meeting) if conflicts is None else conflicts
    by_plan = {d['plan_id']: d for d in analysis['divisions']}
    by_division = {}
    for m in (meeting.matches.filter(stage=Match.POOL).exclude(status=Match.CANCELLED)
              .select_related('a1', 'a2', 'b1', 'b2')):
        by_division.setdefault(m.division_id, []).append(m)
    divisions = [_division(p, by_plan[p.pk], by_division.get(p.division_id, []))
                 for p in meeting.plans.select_related('division', 'meeting').order_by('division__level', 'division__category')]
    warnings = [f"{d['division']}: {w}" for d in divisions for w in d['warnings']]
    warnings += [' '.join(f"{c['time']} {c['detail']}: {' / '.join(c['matches'])}".split())
                 for c in conflicts if not c['hard']]
    digest = hashlib.sha256(json.dumps(sorted(warnings)).encode()).hexdigest()[:16] if warnings else ''
    return {'divisions': divisions, 'warnings': warnings, 'digest': digest}


def publish(meeting, confirmed=''):
    """Publish once the director has confirmed exactly the warnings that exist now."""
    r = review(meeting)
    if r['warnings'] and confirmed != r['digest']:
        raise NeedsConfirmation('Read the publish check below and tick the box to publish anyway.')
    scheduling.publish_meeting(meeting)
