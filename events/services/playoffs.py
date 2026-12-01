"""Seeding review, single-elimination brackets and finishing a division."""
from django.db import transaction
from django.utils import timezone

from competition import playoffs as calc
from competition import standings as rules
from competition import targets

from ..models import Entry, Match
from . import overlaps
from .lineups import snapshot_lineup
from .scheduling import fmt_time
from .standings import division_standings


class PlayoffError(Exception):
    pass


def pool_finished(division):
    return not Match.objects.filter(division=division, stage=Match.POOL, status=Match.SCHEDULED).exists()


def has_results(division):
    return Match.objects.filter(division=division, stage=Match.POOL, status__in=Match.DONE_STATUSES).exists()


def _active_rows(division):
    """Standings of the teams still in. A tie with a withdrawn team is not a tie to settle."""
    rows = [r for r in division_standings(division) if r.entry and r.entry.is_active]
    active = {r.participant for r in rows}
    for r in rows:
        if r.unresolved:
            r.tied_with = tuple(p for p in r.tied_with if p in active)
            r.tied_names = [x.entry.name for x in rows if x.participant in r.tied_with]
            r.unresolved = len(r.tied_with) > 1
    return rows


def seeding_state(division):
    rows = _active_rows(division)
    size = division.playoff_size
    qual_tie = calc.qualification_tie(rows, size) if size else None
    top_tie = None
    if not size and rows and rows[0].unresolved:
        top_tie = rows[0].tied_with
    names = {r.participant: r.entry.name for r in rows}
    return {
        'rows': rows,
        'size': size,
        'enough': len(rows) >= max(size, 2),
        'proposed': [r.entry for r in rows[:size]] if size else [],
        'qualification_tie': [names[p] for p in qual_tie] if qual_tie else [],
        'qualification_tie_ids': list(qual_tie) if qual_tie else [],
        'seeding_ties': [[names[p] for p in g] for g in calc.seeding_ties(rows, size)] if size else [],
        'top_tie': [names[p] for p in top_tie] if top_tie else [],
        'top_tie_ids': list(top_tie) if top_tie else [],
        'pool_finished': pool_finished(division),
        'has_results': has_results(division),
    }


def _order(decision):
    return decision['order'] if isinstance(decision, dict) else decision


def has_expired_decision(division):
    """A tie the director settled whose results have changed since."""
    applied = {r.participant for r in division_standings(division) if r.tiebreak_note == 'director decision'}
    return any(not set(_order(o)) & applied for o in division.tie_overrides)


def resolve_tie(division, ordered_ids):
    """Store the director's order for a tied group."""
    ordered_ids = [int(i) for i in ordered_ids]
    full = next((r.tied_with for r in division_standings(division)
                 if r.unresolved and set(ordered_ids) <= set(r.tied_with)), None)
    active = {r.participant for r in _active_rows(division)}
    rows = {r.participant: r for r in division_standings(division)}
    if full is None or len(set(ordered_ids)) != len(ordered_ids) or set(ordered_ids) & active != set(full) & active:
        raise PlayoffError('The tie has changed. Reload the page and put every tied team in order.')
    ordered_ids += [p for p in full if p not in ordered_ids]      # withdrawn teams go last
    keep = [o for o in division.tie_overrides if not set(_order(o)) & set(ordered_ids)]
    division.tie_overrides = keep + [{'order': ordered_ids,
                                      'record': {str(p): rules.record(rows[p]) for p in ordered_ids}}]
    division.save(update_fields=['tie_overrides'])


def _playoff_meeting(division):
    return division.event.meetings.order_by('-date', '-start_time', '-number').first()


def _bracket_places(division, meeting, size, entries):
    """(round, position) -> (slot, court): after the division's own matches, on free courts, inside the window.

    Any of the seeds may reach a later round, so every round avoids all of them.
    """
    keys = set().union(*(overlaps.entry_keys(e) for e in entries))
    busy, used = {}, {}
    start = 0
    rest = targets.rest_slots(meeting.rest_minutes, meeting.slot_minutes)
    for m in (Match.objects.filter(meeting=meeting, slot_index__isnull=False).exclude(status=Match.CANCELLED)
              .select_related('a1', 'a2', 'b1', 'b2')):
        used.setdefault(m.slot_index, set()).add(m.court)
        busy.setdefault(m.slot_index, set()).update(overlaps.match_keys(m))
        if m.division_id == division.pk or overlaps.match_keys(m) & keys:
            start = max(start, m.slot_index + 1 + rest)
    now = timezone.localtime()
    if meeting.date == now.date():      # never in a slot that has already begun
        while start < meeting.slot_count and meeting.slot_time(start) < now.time():
            start += 1
    must, taken, _ = overlaps.blocked_slots(meeting, keys)
    places, slot = {}, start
    for r in range(1, calc.round_count(size) + 1):
        waiting, last = list(range(size // (2 ** r))), slot
        while waiting:
            if slot >= meeting.slot_count:
                raise PlayoffError(
                    f'The bracket does not fit in {meeting.title}, which ends at {fmt_time(meeting.end_time)}. '
                    'Extend its end time, or add another session for the playoffs, then publish again.')
            if not ((busy.get(slot, set()) | must.get(slot, set())) & keys):
                free = [c for c in range(1, meeting.courts + 1)
                        if c not in used.get(slot, set()) | taken.get(slot, set())]
                for court in free[:len(waiting)]:
                    places[r, waiting.pop(0)] = (slot, court)
                    last = slot
            slot += 1
        slot = last + 1 + rest
    return places


@transaction.atomic
def publish_seeds(division, seed_ids):
    if division.seeds_published:
        raise PlayoffError('Seeds are already published.')
    size = division.playoff_size
    if size not in calc.VALID_SIZES:
        raise PlayoffError('This division has no playoff.')
    state = seeding_state(division)
    if not state['pool_finished']:
        raise PlayoffError('Finish (or resolve) every round-robin match before seeding.')
    if any(not r.played for r in state['rows'][:size]):
        raise PlayoffError('Every qualifying team needs at least one result before seeding.')
    if state['qualification_tie']:
        raise PlayoffError('A tie decides who qualifies. Resolve it before publishing seeds: '
                           + ', '.join(state['qualification_tie']))
    seed_ids = [int(s) for s in seed_ids]
    expected = {e.pk for e in state['proposed']}
    if len(seed_ids) != size or set(seed_ids) != expected:
        raise PlayoffError('Seeds must be the qualifying teams, each listed once.')
    entries = {e.pk: e for e in Entry.objects.filter(pk__in=seed_ids)}
    meeting = _playoff_meeting(division)
    places = _bracket_places(division, meeting, size, entries.values()) if meeting else {}
    for r in range(1, calc.round_count(size) + 1):
        for pos in range(size // (2 ** r)):
            m = Match(event=division.event, division=division, meeting=meeting, stage=Match.PLAYOFF,
                      playoff_round=r, bracket_position=pos)
            if r == 1:
                sa, sb = calc.first_round_pairs(size)[pos]
                m.a1 = entries[seed_ids[sa - 1]]
                m.b1 = entries[seed_ids[sb - 1]]
            if meeting:
                m.slot_index, m.court = places[r, pos]
                m.start_time = meeting.slot_time(m.slot_index)
            m.save()
            snapshot_lineup(m)
    division.seeded_from = [e.pk for e in state['proposed']]
    division.seeds = seed_ids
    division.seeds_published = True
    division.save(update_fields=['seeds', 'seeds_published', 'seeded_from'])


def next_match(match):
    if match.stage != Match.PLAYOFF:
        return None, None
    rounds = calc.round_count(match.division.playoff_size)
    if match.playoff_round >= rounds:
        return None, None
    r, pos, side = calc.next_position(match.playoff_round, match.bracket_position)
    nxt = Match.objects.filter(division=match.division, stage=Match.PLAYOFF,
                               playoff_round=r, bracket_position=pos).first()
    return nxt, side


def check_correction_allowed(match, new_winner_side):
    """A playoff winner can only change while the next match is unplayed."""
    if match.stage != Match.PLAYOFF or match.winner_side in (None, new_winner_side):
        return
    nxt, _ = next_match(match)
    if nxt and nxt.is_done:
        raise PlayoffError('The next playoff round has been played; clear that result first.')


def advance(match):
    """Move a playoff winner forward, or crown the champion after the final."""
    if match.stage != Match.PLAYOFF:
        return
    side = match.winner_side
    division = match.division
    winners = match.side_entries(side) if side else []
    nxt, slot_side = next_match(match)
    if nxt is None:
        division.champion = winners[0] if winners else None
        division.finished = bool(winners)
        division.save(update_fields=['champion', 'finished'])
        return
    field = 'a1' if slot_side == 'A' else 'b1'
    setattr(nxt, field, winners[0] if winners else None)
    nxt.save(update_fields=[field])
    snapshot_lineup(nxt)


def finish_with_leaderboard(division):
    state = seeding_state(division)
    if not state['pool_finished']:
        raise PlayoffError('Some matches are still unplayed.')
    if not state['rows'] or not state['rows'][0].played:
        raise PlayoffError('No results yet.')
    if state['top_tie']:
        raise PlayoffError('First place is tied. Resolve the tie before finishing: ' + ', '.join(state['top_tie']))
    division.champion = state['rows'][0].entry
    division.finished = True
    division.save(update_fields=['champion', 'finished'])


def stale_reason(division):
    """Why the published bracket or winner no longer matches the results, or ''."""
    if division.seeds_published:
        if not pool_finished(division):
            return 'Round-robin matches were cleared or added after the bracket was published.'
        # Someone who withdrew after seeding keeps their place: that is not a changed result.
        size = division.playoff_size
        rows = [r for r in division_standings(division)
                if r.entry and (r.entry.is_active or r.participant in division.seeds)][:size]
        now = [r.participant for r in rows]
        before = division.seeded_from or division.seeds
        changed = now != before if division.seeded_from else set(now) != set(before)
        return 'The standings have changed since the bracket was published.' if changed else ''
    if division.finished and division.champion_id:
        if not pool_finished(division):
            return 'Matches were cleared or added after the winner was declared.'
        rows = [r for r in division_standings(division)
                if r.entry and (r.entry.is_active or r.participant == division.champion_id)]
        if rows and rows[0].participant != division.champion_id:
            return 'The standings have changed since the winner was declared.'
    return ''


@transaction.atomic
def reset_bracket(division):
    """Remove an unplayed bracket so the director can seed again."""
    bracket = Match.objects.filter(division=division, stage=Match.PLAYOFF)
    if not division.seeds_published:
        raise PlayoffError('There is no bracket to remove.')
    if bracket.filter(status__in=Match.DONE_STATUSES).exists():
        raise PlayoffError('A playoff match has a result. Clear it first, then remove the bracket.')
    bracket.delete()
    division.seeds, division.seeded_from, division.seeds_published = [], [], False
    division.champion, division.finished = None, False
    division.save(update_fields=['seeds', 'seeded_from', 'seeds_published', 'champion', 'finished'])


def reopen(division):
    """Take back a leaderboard winner so the division can be finished again."""
    if division.seeds_published or not division.finished:
        raise PlayoffError('This division was not finished on the leaderboard.')
    division.champion, division.finished = None, False
    division.save(update_fields=['champion', 'finished'])
