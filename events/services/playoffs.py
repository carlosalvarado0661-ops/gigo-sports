"""Seeding review, single-elimination brackets and finishing a division."""
from django.db import transaction

from competition import playoffs as calc

from ..models import Entry, Match
from . import overlaps
from .lineups import snapshot_lineup
from .standings import division_standings


class PlayoffError(Exception):
    pass


def pool_finished(division):
    return not Match.objects.filter(division=division, stage=Match.POOL, status=Match.SCHEDULED).exists()


def seeding_state(division):
    rows = [r for r in division_standings(division) if r.entry and r.entry.is_active]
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
    }


def resolve_tie(division, ordered_ids):
    """Store the director's order for a tied group."""
    ordered_ids = [int(i) for i in ordered_ids]
    keep = [o for o in division.tie_overrides if not (set(o) & set(ordered_ids))]
    division.tie_overrides = keep + [ordered_ids]
    division.save(update_fields=['tie_overrides'])


def _playoff_meeting(division):
    return division.event.meetings.order_by('-number').first()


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
    if state['qualification_tie']:
        raise PlayoffError('A tie decides who qualifies. Resolve it before publishing seeds: '
                           + ', '.join(state['qualification_tie']))
    seed_ids = [int(s) for s in seed_ids]
    expected = {e.pk for e in state['proposed']}
    if len(seed_ids) != size or set(seed_ids) != expected:
        raise PlayoffError('Seeds must be the qualifying teams, each listed once.')
    entries = {e.pk: e for e in Entry.objects.filter(pk__in=seed_ids)}
    meeting = _playoff_meeting(division)
    base = 0
    courts = 2
    if meeting:
        courts = meeting.courts
        last = (Match.objects.filter(meeting=meeting).exclude(slot_index__isnull=True)
                .order_by('-slot_index').values_list('slot_index', flat=True).first())
        base = (last + 1) if last is not None else 0

    taken = set()
    if meeting:
        keys = set().union(*(overlaps.entry_keys(e) for e in entries.values()))
        must, used_courts, _ = overlaps.blocked_slots(meeting, keys, slots=base + meeting.slot_count + 60)
        taken = ({s for s, busy in must.items() if busy & keys}
                 | {s for s, used in used_courts.items() if any(c <= courts for c in used)})
    slot = base
    for r in range(1, calc.round_count(size) + 1):
        n_matches = size // (2 ** r)
        rows = -(-n_matches // courts)
        while any(s in taken for s in range(slot, slot + rows)):      # another meeting that day
            slot += 1
        for pos in range(n_matches):
            m = Match(event=division.event, division=division, meeting=meeting, stage=Match.PLAYOFF,
                      playoff_round=r, bracket_position=pos)
            if r == 1:
                sa, sb = calc.first_round_pairs(size)[pos]
                m.a1 = entries[seed_ids[sa - 1]]
                m.b1 = entries[seed_ids[sb - 1]]
            if meeting:
                m.slot_index = slot + pos // courts
                m.court = pos % courts + 1
                m.start_time = meeting.slot_time(m.slot_index)
            m.save()
            snapshot_lineup(m)
        slot += rows
    division.seeds = seed_ids
    division.seeds_published = True
    division.save(update_fields=['seeds', 'seeds_published'])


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
    if state['top_tie']:
        raise PlayoffError('First place is tied. Resolve the tie before finishing: ' + ', '.join(state['top_tie']))
    if not state['rows']:
        raise PlayoffError('No results yet.')
    division.champion = state['rows'][0].entry
    division.finished = True
    division.save(update_fields=['champion', 'finished'])
