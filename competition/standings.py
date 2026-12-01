"""Standings tables.

Standings are always recomputed from the current match results, so a
corrected score replaces the old one instead of being counted twice.

Provisional tie-break order (see COMPETITION_RULES.md):
  basis 'wins':   wins, fewer losses, head-to-head (fixed teams only),
                  point differential, points scored.
  basis 'points': points scored, wins, point differential, head-to-head.
Anything still tied is flagged ``unresolved`` until the director orders it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Hashable

BASIS_WINS = 'wins'
BASIS_POINTS = 'points'


@dataclass
class MatchResult:
    match_id: Hashable
    side_a: tuple
    side_b: tuple
    score_a: int | None = None
    score_b: int | None = None
    forfeit_winner: str | None = None   # 'A' or 'B' when the match was forfeited
    forfeit_points: int = 11
    no_loss: frozenset = frozenset()     # forfeiting side's members who did not cause it

    def effective_scores(self):
        if self.forfeit_winner == 'A':
            return self.forfeit_points, 0
        if self.forfeit_winner == 'B':
            return 0, self.forfeit_points
        return self.score_a, self.score_b

    @property
    def winner(self):
        a, b = self.effective_scores()
        if a is None or b is None or a == b:
            return None
        return 'A' if a > b else 'B'


@dataclass
class StandingRow:
    participant: Hashable
    played: int = 0
    wins: int = 0
    losses: int = 0
    points_for: int = 0
    points_against: int = 0
    forfeits: int = 0
    rank: int = 0
    unresolved: bool = False
    tied_with: tuple = field(default_factory=tuple)
    tiebreak_note: str = ''

    @property
    def diff(self) -> int:
        return self.points_for - self.points_against


def tally(participants, results: list[MatchResult]) -> dict:
    rows = {p: StandingRow(p) for p in participants}
    for r in results:
        a, b = r.effective_scores()
        winner = r.winner
        if winner is None:
            continue
        for side, mine, theirs, won in ((r.side_a, a, b, winner == 'A'), (r.side_b, b, a, winner == 'B')):
            for p in side:
                if not won and p in r.no_loss:
                    continue
                row = rows.setdefault(p, StandingRow(p))
                row.played += 1
                row.wins += int(won)
                row.losses += int(not won)
                row.points_for += mine
                row.points_against += theirs
                if r.forfeit_winner and not won:
                    row.forfeits += 1
    return rows


def _head_to_head(group: list[StandingRow], results: list[MatchResult]) -> dict:
    ids = {row.participant for row in group}
    wins = defaultdict(int)
    for r in results:
        if len(r.side_a) != 1 or len(r.side_b) != 1:
            continue
        a, b = r.side_a[0], r.side_b[0]
        if a in ids and b in ids and r.winner:
            wins[a if r.winner == 'A' else b] += 1
    return wins


def _split(group, key):
    out = defaultdict(list)
    for row in group:
        out[key(row)].append(row)
    return [out[k] for k in sorted(out, reverse=True)]


LABELS = {'wins': 'Most wins', 'head-to-head': 'Head-to-head wins among the tied teams',
          'point differential': 'Point differential', 'points scored': 'Points scored'}


def _tiebreaks(basis, team_format):
    if basis == BASIS_POINTS:
        return ['wins', 'point differential'] + (['head-to-head'] if team_format else [])
    return (['head-to-head'] if team_format else []) + ['point differential', 'points scored']


def ranking_rules(basis, team_format) -> list[str]:
    """The order used below, in words."""
    first = ['Most points scored'] if basis == BASIS_POINTS else ['Most wins', 'Fewest losses']
    return first + [LABELS[n] for n in _tiebreaks(basis, team_format)] + ['Director decision']


def record(row) -> list:
    """What a director's decision about a tie depends on."""
    return [row.wins, row.losses, row.points_for, row.points_against]


def _decision(group, overrides):
    """The director's order for this group, unless their results changed since."""
    ids = {r.participant for r in group}
    for o in overrides or []:
        order, then = (o['order'], o['record']) if isinstance(o, dict) else (o, None)
        if ids <= set(order) and (then is None or all(then.get(str(r.participant)) == record(r) for r in group)):
            return order
    return None


def compute_standings(participants, results: list[MatchResult], basis: str = BASIS_WINS,
                      overrides: list[list] | None = None) -> list[StandingRow]:
    """Return rows in rank order. ``overrides`` are director-supplied orders
    for groups the rules could not separate: a plain list, or {'order', 'record'}
    which stops counting when a tied record changes."""
    rows = list(tally(participants, results).values())
    team_format = all(len(r.side_a) == 1 and len(r.side_b) == 1 for r in results)

    primary = (lambda r: (r.points_for,)) if basis == BASIS_POINTS else (lambda r: (r.wins, -r.losses))
    keys = {
        'wins': lambda g: (lambda r: r.wins),
        'head-to-head': lambda g: (lambda r, h=_head_to_head(g, results): h[r.participant]),
        'point differential': lambda g: (lambda r: r.diff),
        'points scored': lambda g: (lambda r: r.points_for),
    }
    steps = [(name, keys[name]) for name in _tiebreaks(basis, team_format)]

    def resolve(group, step_index=0, note=''):
        if len(group) == 1:
            group[0].tiebreak_note = note
            return [[group[0]]]
        if step_index >= len(steps):
            return [group]
        name, make_key = steps[step_index]
        parts = _split(group, make_key(group))
        out = []
        for part in parts:
            n = (f'{note}, then {name}' if note else name) if len(parts) > 1 else note
            out.extend(resolve(part, step_index + 1, n))
        return out

    ordered_groups = []
    for group in _split(rows, primary):
        ordered_groups.extend(resolve(group))

    final: list[StandingRow] = []
    rank = 1
    for group in ordered_groups:
        if len(group) > 1:
            order = _decision(group, overrides)
            if order:
                group.sort(key=lambda r: order.index(r.participant))
                for row in group:
                    row.tiebreak_note = 'director decision'
                    row.rank = rank
                    rank += 1
                    final.append(row)
                continue
            tied = tuple(r.participant for r in group)
            for row in group:
                row.rank = rank
                row.unresolved = True
                row.tied_with = tied
                final.append(row)
            rank += len(group)
        else:
            group[0].rank = rank
            final.append(group[0])
            rank += 1
    return final
