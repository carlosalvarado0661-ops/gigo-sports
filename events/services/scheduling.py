"""Weekly planner: analyse targets, generate, validate, publish and copy meetings."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from competition import pairing, rotation, scheduler, targets

from ..models import Match, Meeting, MeetingPlan, RequestedPairing
from . import overlaps
from .lineups import snapshot_lineup
from .overlaps import entry_keys, match_keys  # noqa: F401  (also used by callers of this module)


# ---------------------------------------------------------------- helpers

def fmt_time(t) -> str:
    return t.strftime('%I:%M %p').lstrip('0') if t else ''


def _describe_suggestions(meeting, suggestions):
    out = []
    for s in suggestions:
        s = dict(s)
        if s.get('kind') == 'extend':
            end = (datetime.combine(meeting.date, meeting.end_time) + timedelta(minutes=s['minutes'])).time()
            s['text'] = f"Extend the end time by {s['minutes']} minutes to {fmt_time(end)}."
        out.append(s)
    return out


def season_counts(division, exclude_meeting=None) -> Counter:
    """Matches already scheduled or played per entry in other meetings."""
    qs = Match.objects.filter(division=division, stage=Match.POOL).exclude(status=Match.CANCELLED)
    if exclude_meeting is not None:
        qs = qs.exclude(meeting=exclude_meeting)
    counts = Counter()
    for m in qs:
        for eid in m.entry_ids():
            counts[eid] += 1
    return counts


def pair_history(division, exclude_meeting=None):
    """Opponent history (fixed) plus partner/opponent history (scramble) from other meetings."""
    qs = (Match.objects.filter(division=division, stage=Match.POOL)
          .exclude(status=Match.CANCELLED))
    if exclude_meeting is not None:
        qs = qs.exclude(meeting=exclude_meeting)
    opponents, partners = Counter(), Counter()
    for m in qs:
        a, b = m.side_entry_ids('A'), m.side_entry_ids('B')
        for x in a:
            for y in b:
                opponents[frozenset((x, y))] += 1
        for side in (a, b):
            if len(side) == 2:
                partners[frozenset(side)] += 1
    return opponents, partners


# ---------------------------------------------------------------- analysis

def choice_basis(rule, per_entry, total, roster_count) -> str:
    return f"{rule or 'count'}|{per_entry or ''}|{total or ''}|{roster_count}"


def effective_choice(values, roster_count) -> str:
    """The director's decision, unless it was made for different numbers."""
    basis = values.get('choice_basis')
    now = choice_basis(values.get('rule'), values.get('matches_per_entry'), values.get('total_matches'), roster_count)
    return '' if basis and basis != now else values.get('target_choice') or ''


def analyze_division(plan_values: dict, division, roster_count: int, meeting_values: dict) -> dict:
    """Analyse one division's targets from plain values (form or model)."""
    rule = plan_values.get('rule') or 'count'
    per = plan_values.get('matches_per_entry')
    total = plan_values.get('total_matches')
    choice = effective_choice(plan_values, roster_count)
    policy = plan_values.get('rematch_policy') or 'avoid_meeting'
    noun = division.unit
    out = {'division_id': division.pk, 'division': division.name, 'unit': noun,
           'format': division.get_format_display(), 'roster': roster_count, 'rule': rule,
           'notes': [], 'rotation': None}

    if division.is_scramble and rule in ('rr1', 'rr2'):
        rule = 'rotation'
        out['notes'].append('Scrambles use partner rotation instead of every-opponent rules.')
    if not division.is_scramble and rule == 'rotation':
        rule = 'rr1'
        out['notes'].append('Partner rotation applies to scrambles; fixed teams use every opponent once.')
    out['rule'] = rule

    if rule == 'rotation':
        slots = targets.slot_count(meeting_values['window'], meeting_values['slot'])
        chk = rotation.check_rotation(roster_count, meeting_values['courts'], slots, meeting_values['slot'])
        out['rotation'] = chk.as_dict()
        total_rot = chk.rounds * chk.matches_per_round if chk.possible else None
        out['target'] = {
            'status': 'ok' if chk.possible else 'invalid', 'ready': chk.possible, 'total': total_rot,
            'summary': chk.messages[0] if chk.messages else '',
            'messages': chk.messages[1:], 'choices': [],
            'distribution_text': (f"each player plays {chk.rounds - (1 if roster_count % 4 == 1 else 0)} matches"
                                  if chk.possible else ''),
            'max_per': (chk.rounds - (1 if roster_count % 4 == 1 else 0)) if chk.possible else 0,
        }
        return out

    a = targets.analyze_targets(roster_count, per, total, rule=rule, per_match=division.per_match,
                                choice=choice, noun=noun)
    d = a.as_dict()
    d['max_per'] = max(a.distribution) if a.distribution else 0
    if plan_values.get('target_choice') and not choice and a.choices:
        out['notes'].append('Your earlier decision was for different numbers. Choose again.')
    out['target'] = d
    if a.ready and not division.is_scramble:
        note = targets.rematch_note(roster_count, d['max_per'], noun, policy)
        if note:
            out['notes'].append(note)
    return out


def analyze_meeting(meeting, plan_overrides: dict | None = None, meeting_overrides: dict | None = None) -> dict:
    """Full planner analysis. Overrides let the live preview use unsaved form values."""
    mv = {'courts': meeting.courts, 'window': meeting.window_minutes, 'slot': meeting.slot_minutes,
          'rest': meeting.rest_minutes}
    mv.update(meeting_overrides or {})
    divisions = []
    total = 0
    max_per = 0
    parallel = 0
    all_ready = True
    for plan in meeting.plans.select_related('division').order_by('division__level', 'division__category'):
        values = {'rule': plan.rule, 'matches_per_entry': plan.matches_per_entry,
                  'total_matches': plan.total_matches, 'target_choice': plan.target_choice,
                  'rematch_policy': plan.rematch_policy, 'choice_basis': plan.choice_basis}
        roster_count = len(plan.roster())
        if plan_overrides and plan.pk in plan_overrides:
            values.update(plan_overrides[plan.pk])
            roster_count = plan_overrides[plan.pk].get('roster_count', roster_count)
        d = analyze_division(values, plan.division, roster_count, mv)
        d['plan_id'] = plan.pk
        divisions.append(d)
        t = d['target']
        if t.get('ready'):
            total += t['total'] or 0
            max_per = max(max_per, t.get('max_per') or 0)
        else:
            all_ready = False
        parallel += roster_count // plan.division.per_match
    cap = targets.analyze_capacity(total, mv['courts'], mv['window'], mv['slot'], mv['rest'],
                                   max_per_participant=max_per, max_parallel=parallel or None,
                                   noun='team or player')
    capd = cap.as_dict()
    capd['suggestions'] = _describe_suggestions(meeting, capd['suggestions'])
    return {'divisions': divisions, 'total': total, 'capacity': capd,
            'ready': all_ready and bool(divisions), 'window': mv['window'],
            'slots': targets.slot_count(mv['window'], mv['slot'])}


# ---------------------------------------------------------------- generation

class _Proposed:
    def __init__(self, division, a, b, hint=0):
        self.division = division
        self.a = list(a)   # entries on side A
        self.b = list(b)
        self.hint = hint

    def keys(self):
        k = set()
        for e in self.a + self.b:
            k |= entry_keys(e)
        return frozenset(k)


def _distribute(roster, dist: dict, season: Counter, played: Counter) -> dict:
    """Give the higher match counts to entries that already played more of them
    this meeting, then to entries with fewer season matches."""
    ordered = sorted(roster, key=lambda e: (-played.get(e.pk, 0), season.get(e.pk, 0), e.spot, e.pk))
    counts = []
    for matches in sorted(dist, reverse=True):
        counts += [matches] * dist[matches]
    return {e.pk: c for e, c in zip(ordered, counts)}


def _propose_division(plan, analysis, locked, seed):
    """Return (proposals, requested_per_entry, notes)."""
    division = plan.division
    roster = plan.roster()
    by_id = {e.pk: e for e in roster}
    ids = [e.pk for e in roster]
    notes = []
    locked_counts = Counter(eid for m in locked for eid in m.entry_ids())
    rule = analysis['rule']
    target = analysis['target']
    proposals = []
    requested = {}

    if not division.is_scramble:
        opp_hist, _ = pair_history(division, exclude_meeting=plan.meeting)
        if rule in ('rr1', 'rr2'):
            cycles = 1 if rule == 'rr1' else 2
            played_pairs = Counter(frozenset(m.entry_ids()) for m in locked)
            for r_idx, rnd in enumerate(pairing.round_robin_rounds(ids, cycles)):
                for a, b in rnd:
                    k = frozenset((a, b))
                    if played_pairs[k]:
                        played_pairs[k] -= 1
                        continue
                    proposals.append(_Proposed(division, [by_id[a]], [by_id[b]], r_idx))
            requested = {eid: cycles * (len(ids) - 1) for eid in ids}
        else:
            season = season_counts(division, exclude_meeting=plan.meeting)
            requested = _distribute(roster, {int(k): v for k, v in target['distribution'].items()}, season,
                                    locked_counts)
            remaining = {eid: max(0, requested[eid] - locked_counts.get(eid, 0)) for eid in ids}
            req_pairs = [(p.entry_a_id, p.entry_b_id) for p in plan.requested.all()
                         if p.entry_a_id in by_id and p.entry_b_id in by_id]
            played = Counter(frozenset(m.entry_ids()) for m in locked)
            res = pairing.choose_matchups(ids, remaining, history=opp_hist, policy=plan.rematch_policy,
                                          required=req_pairs, seed=seed, played=played)
            hints = pairing.order_into_rounds(res.matchups)
            for (a, b), h in zip(res.matchups, hints):
                proposals.append(_Proposed(division, [by_id[a]], [by_id[b]], h))
            for w in res.warnings:
                if w[0] == 'repeats':
                    notes.append(f"{w[1]} rematch{'es' if w[1] != 1 else ''} could not be avoided this meeting.")
                elif w[0] == 'over':
                    notes.append(f"Requested pairing gives {by_id[w[1]].name} {w[2]} matches (target {w[3]}).")
                elif w[0] == 'unmet':
                    for eid, n in w[1].items():
                        notes.append(f"{by_id[eid].name} is short {n} match{'es' if n != 1 else ''}: "
                                     f"no eligible opponent left.")
            if plan.rematch_policy != 'allow':
                if res.repeats_with_history and plan.rematch_policy == 'avoid_league':
                    notes.append(f"{res.repeats_with_history} pairing(s) repeat an earlier week "
                                 f"(not enough new opponents left).")
    else:
        opp_hist, partner_hist = pair_history(division, exclude_meeting=plan.meeting)
        if rule == 'rotation':
            done = [m.side_entry_ids(side) for m in locked for side in 'AB' if len(m.side_entry_ids(side)) == 2]
            rounds, unmatched = rotation.remaining_rotation(ids, done, seed=seed)
            per_player = Counter(locked_counts)
            for r_idx, rnd in enumerate(rounds):
                for (p1, p2), (p3, p4) in rnd.matches:
                    proposals.append(_Proposed(division, [by_id[p1], by_id[p2]], [by_id[p3], by_id[p4]], r_idx))
                    for p in (p1, p2, p3, p4):
                        per_player[p] += 1
            requested = dict(per_player)
            for x, y in unmatched:
                notes.append(f'{by_id[x].name} and {by_id[y].name} could not be partnered around the played matches.')
        else:
            total = max(0, target['total'] - len(locked))
            for m in locked:
                a, b = m.side_entry_ids('A'), m.side_entry_ids('B')
                for side in (a, b):
                    if len(side) == 2:
                        partner_hist[frozenset(side)] += 3      # a repeat today is worse than an old one
                for x in a:
                    for y in b:
                        opp_hist[frozenset((x, y))] += 3
            rounds = rotation.scramble_matches(ids, total, courts_per_round=plan.meeting.courts,
                                               partner_history=partner_hist, opponent_history=opp_hist,
                                               seed=seed, played=locked_counts)
            for r_idx, rnd in enumerate(rounds):
                for (p1, p2), (p3, p4) in rnd.matches:
                    proposals.append(_Proposed(division, [by_id[p1], by_id[p2]], [by_id[p3], by_id[p4]], r_idx))
            actual = Counter(e.pk for p in proposals for e in p.a + p.b)
            requested = {eid: actual.get(eid, 0) + locked_counts.get(eid, 0) for eid in ids}
    return proposals, requested, notes


@transaction.atomic
def generate_meeting(meeting, seed: int = 0) -> dict:
    """Replace this meeting's unplayed matches with a new schedule.

    Completed/forfeited matches keep their court and slot; other meetings are
    never touched. A division whose targets do not work keeps the matches it
    has. For a published meeting use ``proposals.propose`` instead, so players
    do not see the change until it is published.
    """
    analysis = analyze_meeting(meeting)
    not_ready = [d['division_id'] for d in analysis['divisions'] if not d['target'].get('ready')]
    Match.objects.filter(meeting=meeting, stage=Match.POOL,
                         status__in=[Match.SCHEDULED, Match.CANCELLED]).exclude(division_id__in=not_ready).delete()
    locked = list(Match.objects.filter(meeting=meeting).filter(status__in=Match.DONE_STATUSES)
                  .select_related('a1', 'a2', 'b1', 'b2', 'division'))
    # Playoff matches, and the matches of divisions that are not being regenerated.
    locked_playoff = list(Match.objects.filter(meeting=meeting, status=Match.SCHEDULED, slot_index__isnull=False)
                          .select_related('a1', 'a2', 'b1', 'b2'))

    report = {'generated_at': timezone.now().isoformat(), 'divisions': [], 'problems': [],
              'suggestions': [], 'capacity': analysis['capacity'], 'blocked': []}
    proposals = []
    requested_by_div = {}
    plans = list(meeting.plans.select_related('division', 'meeting'))
    a_by_plan = {d['plan_id']: d for d in analysis['divisions']}
    for i, plan in enumerate(plans):
        a = a_by_plan[plan.pk]
        if plan.target_choice and not plan.choice_basis:      # from now on it only counts for these numbers
            plan.choice_basis = choice_basis(plan.rule, plan.matches_per_entry, plan.total_matches, a['roster'])
            plan.save(update_fields=['choice_basis'])
        if not a['target'].get('ready'):
            report['blocked'].append({'division': plan.division.name,
                                      'reason': a['target'].get('summary') or 'Targets need attention.',
                                      'too_few': a['roster'] < plan.division.per_match})
            continue
        div_locked = [m for m in locked if m.division_id == plan.division_id and m.stage == Match.POOL]
        props, requested, notes = _propose_division(plan, a, div_locked, seed + i)
        proposals += props
        requested_by_div[plan.division_id] = (plan, requested, notes, a)

    specs = []
    for idx, p in enumerate(proposals):
        specs.append(scheduler.MatchSpec(('new', idx), p.keys(), round_hint=p.hint))
    for m in locked + locked_playoff:
        if m.slot_index is not None:
            specs.append(scheduler.MatchSpec(('old', m.pk), match_keys(m), fixed_slot=m.slot_index,
                                             fixed_court=m.court))
    slots = meeting.slot_count
    rest = targets.rest_slots(meeting.rest_minutes, meeting.slot_minutes)
    all_keys = set().union(*(s.keys for s in specs)) if specs else set()
    must, taken_courts, should = overlaps.blocked_slots(meeting, all_keys)
    everything = {s: must.get(s, set()) | should.get(s, set()) for s in set(must) | set(should)}
    result = scheduler.assign_slots(specs, meeting.courts, slots, rest, seed=seed,
                                    busy_slots=everything, busy_courts=taken_courts)
    if result.unplaced and should:      # players' other events are avoided only when that still fits
        again = scheduler.assign_slots(specs, meeting.courts, slots, rest, seed=seed,
                                       busy_slots=must, busy_courts=taken_courts)
        if len(again.unplaced) < len(result.unplaced):
            result = again

    created = []
    for idx, p in enumerate(proposals):
        placed = result.placements.get(('new', idx))
        m = Match(event=meeting.event, division=p.division, meeting=meeting, stage=Match.POOL,
                  a1=p.a[0], a2=p.a[1] if len(p.a) > 1 else None,
                  b1=p.b[0], b2=p.b[1] if len(p.b) > 1 else None)
        if placed:
            m.slot_index, m.court = placed
            m.start_time = meeting.slot_time(m.slot_index)
        m.save()
        snapshot_lineup(m)
        created.append(m)

    unplaced = [m for m in created if m.slot_index is None]
    for div_id, (plan, requested, notes, a) in requested_by_div.items():
        div_matches = [m for m in created if m.division_id == div_id] + \
                      [m for m in locked if m.division_id == div_id and m.stage == Match.POOL]
        sched = Counter()
        for m in div_matches:
            if m.slot_index is not None:
                for eid in m.entry_ids():
                    sched[eid] += 1
        rows = []
        for e in plan.roster():
            rows.append({'entry_id': e.pk, 'name': e.name, 'requested': requested.get(e.pk, 0),
                         'scheduled': sched.get(e.pk, 0)})
        report['divisions'].append({
            'division_id': div_id, 'division': plan.division.name, 'unit': plan.division.unit,
            'requested_total': a['target']['total'],
            'scheduled_total': sum(1 for m in div_matches if m.slot_index is not None),
            'unplaced': sum(1 for m in div_matches if m.slot_index is None),
            'entries': rows, 'notes': notes, 'summary': a['target'].get('summary', ''),
        })

    if unplaced:
        report['problems'].append(
            f"{len(unplaced)} match{'es' if len(unplaced) != 1 else ''} could not be placed and "
            f"{'are' if len(unplaced) != 1 else 'is'} listed as UNSCHEDULED below. Nothing was dropped.")
        report['problems'] += analysis['capacity']['issues']
        sugg = list(analysis['capacity']['suggestions'])
        if not sugg:
            end = (datetime.combine(meeting.date, meeting.end_time) +
                   timedelta(minutes=meeting.slot_minutes)).time()
            report['problems'].append('Courts and time would fit on paper, but overlapping players or rest '
                                      'periods prevent a clean packing.')
            sugg.append({'kind': 'extend', 'minutes': meeting.slot_minutes,
                         'text': f"Add one more slot: extend the end time to {fmt_time(end)}."})
            if meeting.rest_minutes:
                sugg.append({'kind': 'rest', 'minutes': 0, 'text': 'Or reduce the rest period.'})
        report['suggestions'] = sugg
    for b in report['blocked']:
        report['problems'].append(f"{b['division']}: not generated — {b['reason']} Its current matches were kept.")
    meeting.report = report
    if meeting.status == Meeting.COMPLETED:
        meeting.status = Meeting.PUBLISHED
    meeting.save(update_fields=['report', 'status'])
    return report


# ---------------------------------------------------------------- validation

def meeting_conflicts(meeting) -> list[dict]:
    matches = list(Match.objects.filter(meeting=meeting).exclude(status=Match.CANCELLED)
                   .select_related('a1', 'a2', 'b1', 'b2'))
    placed = [(m.pk, match_keys(m), m.slot_index, m.court) for m in matches]
    rest = targets.rest_slots(meeting.rest_minutes, meeting.slot_minutes)
    out = []
    labels = {m.pk: m for m in matches}
    for c in scheduler.find_conflicts(placed, meeting.courts, meeting.slot_count, rest):
        guest = c.kind == 'overlap' and not overlaps.certain(c.shared)
        hard = c.kind in ('overlap', 'court') and not guest
        detail = 'guests with the same name in two matches' if guest else c.detail
        out.append({'kind': 'guest' if guest else c.kind, 'hard': hard, 'match_ids': list(c.keys), 'detail': detail,
                    'time': fmt_time(meeting.slot_time(c.slot)) if c.slot is not None else '',
                    'matches': [str(labels[k]) for k in c.keys if k in labels]})
    for m in matches:
        if m.slot_index is None and not m.is_done:
            out.append({'kind': 'unscheduled', 'hard': True, 'match_ids': [m.pk],
                        'detail': 'no court or time yet', 'time': '', 'matches': [str(m)]})
    for c in overlaps.cross_meeting_conflicts(meeting, matches):
        c['time'] = fmt_time(meeting.slot_time(c.pop('slot')))
        out.append(c)
    return out


# ---------------------------------------------------------------- changing a published meeting

class ScheduleConflict(Exception):
    pass


def _blocking(meeting):
    return {(c['kind'], c['detail'], tuple(sorted(c['match_ids']))): c for c in meeting_conflicts(meeting)
            if (c['hard'] and c['kind'] != 'unscheduled') or c['kind'] == 'window'}


@contextmanager
def guard_published(meeting):
    """Undo the enclosed change if it gives a published meeting a new clash."""
    with transaction.atomic():
        before = Meeting.objects.get(pk=meeting.pk)
        had = _blocking(before) if before.is_published else {}
        yield before
        if before.is_published:
            new = [c for k, c in _blocking(Meeting.objects.get(pk=meeting.pk)).items() if k not in had]
            if new:
                raise ScheduleConflict('; '.join(f"{c['time']} {c['detail']}".strip() for c in new[:3]))


def move_match(match, old, meeting, slot, court):
    """Put a match in a slot of ``meeting`` (formerly ``old``), noting the move for players."""
    new_time = meeting.slot_time(slot) if slot is not None else None
    moved = (old.date, match.start_time, match.court) != (meeting.date, new_time, court)
    if moved and old.is_published and match.slot_index is not None:
        day = f'{old.date:%b} {old.date.day} ' if old.date != meeting.date else ''
        match.was_rescheduled = True
        match.reschedule_note = f'Moved from {day}{fmt_time(match.start_time)} court {match.court}'
    match.slot_index, match.court, match.start_time = slot, court, new_time


def sync_times(meeting, old, **only):
    """After settings change, give every unplayed match the time its slot now has."""
    for m in meeting.matches.filter(status=Match.SCHEDULED, slot_index__isnull=False, **only):
        if (m.start_time, old.date) != (meeting.slot_time(m.slot_index), meeting.date):
            move_match(m, old, meeting, m.slot_index, m.court)
            m.save(update_fields=['start_time', 'was_rescheduled', 'reschedule_note'])


def save_settings(meeting, save):
    """Save planner settings. A published meeting refuses settings its schedule cannot keep."""
    with guard_published(meeting) as before:
        save()
        sync_times(Meeting.objects.get(pk=meeting.pk), before)
    Meeting.objects.filter(pk=meeting.pk).update(proposal=None)      # it was based on the old settings


def publish_meeting(meeting):
    problems = [c for c in meeting_conflicts(meeting) if c['hard']]
    if problems:
        raise ValueError(f"Fix {len(problems)} schedule problem(s) before publishing.")
    if not Match.objects.filter(meeting=meeting).exists():
        raise ValueError('Generate or add matches before publishing.')
    meeting.status = Meeting.PUBLISHED
    meeting.published_at = timezone.now()
    meeting.save(update_fields=['status', 'published_at'])


# ---------------------------------------------------------------- meetings

def ensure_plans(meeting):
    """Every division gets a plan row for the meeting."""
    existing = set(meeting.plans.values_list('division_id', flat=True))
    for division in meeting.event.divisions.all():
        if division.pk not in existing:
            MeetingPlan.objects.create(meeting=meeting, division=division,
                                       rule='rotation' if division.is_scramble else 'count',
                                       matches_per_entry=None if division.is_scramble else 2)


@transaction.atomic
def copy_meeting(source: Meeting) -> Meeting:
    """Create the next meeting with the same settings, a week later."""
    event = source.event
    number = (event.meetings.order_by('-number').values_list('number', flat=True).first() or 0) + 1
    new = Meeting.objects.create(
        event=event, number=number, date=source.date + timedelta(days=7),
        start_time=source.start_time, end_time=source.end_time, courts=source.courts,
        slot_minutes=source.slot_minutes, rest_minutes=source.rest_minutes)
    for plan in source.plans.all():
        copy = MeetingPlan.objects.create(
            meeting=new, division=plan.division, rule=plan.rule, matches_per_entry=plan.matches_per_entry,
            total_matches=plan.total_matches, target_choice=plan.target_choice, choice_basis=plan.choice_basis,
            rematch_policy=plan.rematch_policy)
        copy.absent.set(plan.absent.filter(status='active'))
        for rp in plan.requested.all():
            if rp.entry_a.is_active and rp.entry_b.is_active:
                RequestedPairing.objects.create(plan=copy, entry_a=rp.entry_a, entry_b=rp.entry_b)
    ensure_plans(new)
    return new


def meeting_grid(meeting, include_unpublished=True):
    """Rows of time slots for display: matches by court plus who sits out."""
    matches = list(Match.objects.filter(meeting=meeting).exclude(status=Match.CANCELLED)
                   .select_related('a1', 'a2', 'b1', 'b2', 'division')
                   .prefetch_related('lineup'))
    rosters = {}
    for plan in meeting.plans.select_related('division'):
        rosters[plan.division_id] = plan.roster()
    by_slot = defaultdict(list)
    for m in matches:
        by_slot[m.slot_index].append(m)
    rows = []
    last = max((s for s in by_slot if s is not None), default=-1)
    for slot in range(max(meeting.slot_count, last + 1)):
        ms = sorted(by_slot.get(slot, []), key=lambda m: m.court or 0)
        playing = {eid for m in ms for eid in m.entry_ids()}
        out = [e for roster in rosters.values() for e in roster if e.pk not in playing] if ms else []
        courts = {m.court: m for m in ms}
        # Finished rows show when they were really played, even if the start time changed later.
        played = ms and all(m.is_done and m.start_time for m in ms)
        rows.append({'slot': slot, 'time': ms[0].start_time if played else meeting.slot_time(slot), 'matches': ms,
                     'by_court': [courts.get(c) for c in range(1, meeting.courts + 1)],
                     'sitting_out': out, 'in_window': slot < meeting.slot_count})
    while rows and not rows[-1]['matches'] and not rows[-1]['in_window']:
        rows.pop()
    unplaced = by_slot.get(None, [])
    cancelled = list(Match.objects.filter(meeting=meeting, status=Match.CANCELLED)
                     .select_related('a1', 'a2', 'b1', 'b2', 'division').prefetch_related('lineup')
                     .order_by('slot_index', 'court', 'pk'))
    return {'rows': rows, 'unplaced': unplaced, 'cancelled': cancelled, 'courts': list(range(1, meeting.courts + 1))}


def current_round(meeting):
    """The earliest slot that still has unfinished matches."""
    pending = (Match.objects.filter(meeting=meeting, status=Match.SCHEDULED, slot_index__isnull=False)
               .order_by('slot_index').values_list('slot_index', flat=True).first())
    if pending is None:
        return None, []
    ms = list(Match.objects.filter(meeting=meeting, slot_index=pending).exclude(status=Match.CANCELLED)
              .select_related('a1', 'a2', 'b1', 'b2', 'division').prefetch_related('lineup')
              .order_by('court'))
    return pending, ms
