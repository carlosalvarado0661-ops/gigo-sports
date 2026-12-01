"""Standings for a division, built from the current match rows."""
from competition import standings as calc

from ..models import Entry, Match


def left_behind(match, division, entries):
    """Scramble: when someone withdraws, opponents win by default and the
    withdrawn player loses, but their partner for that match does not."""
    if not division.is_scramble or match.status != Match.FORFEIT or not match.forfeit_winner:
        return frozenset()
    losers = match.side_entry_ids('B' if match.forfeit_winner == 'A' else 'A')

    def had_withdrawn(pk):
        e = entries.get(pk)
        return bool(e and e.withdrawn_at and match.score_entered_at and e.withdrawn_at <= match.score_entered_at)
    if not any(had_withdrawn(pk) for pk in losers):
        return frozenset()
    return frozenset(pk for pk in losers if not had_withdrawn(pk))


def results_for(division, meeting=None, stage=Match.POOL, entries=None):
    qs = Match.objects.filter(division=division, stage=stage, status__in=Match.DONE_STATUSES)
    if meeting is not None:
        qs = qs.filter(meeting=meeting)
    if entries is None:
        entries = {e.pk: e for e in Entry.objects.filter(division=division)}
    out = []
    for m in qs:
        out.append(calc.MatchResult(
            m.pk, m.side_entry_ids('A'), m.side_entry_ids('B'), m.score_a, m.score_b,
            forfeit_winner=(m.forfeit_winner or None) if m.status == Match.FORFEIT else None,
            forfeit_points=division.event.forfeit_points, no_loss=left_behind(m, division, entries)))
    return out


def division_standings(division, meeting=None):
    """Rows with `entry` attached, in rank order."""
    entries = {e.pk: e for e in Entry.objects.filter(division=division).select_related('player1', 'player2', 'division')}
    results = results_for(division, meeting, entries=entries)
    with_results = {p for r in results for p in r.side_a + r.side_b}
    participants = [e.pk for e in entries.values() if e.is_active or e.pk in with_results]
    rows = calc.compute_standings(participants, results, basis=division.event.ranking_basis,
                                  overrides=division.tie_overrides if meeting is None else None)
    for row in rows:
        row.entry = entries.get(row.participant)
        row.tied_names = [entries[p].name for p in row.tied_with if p in entries]
    return rows
