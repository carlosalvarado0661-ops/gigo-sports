"""Standings tables.

Standings are always recomputed from the current match results, so a
corrected score replaces the old one instead of being counted twice.

A primary method ranks everyone; the organizer's tiebreakers are used, in order,
only inside a group the method leaves level. Anything still tied is flagged
``unresolved`` until the director orders it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Hashable

BASIS_RECORD = 'record'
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

    @property
    def win_pct(self) -> Fraction:
        """Exact, so 1-2 and 2-4 are level. Nothing played counts as 0."""
        return Fraction(self.wins, self.played) if self.played else Fraction(0)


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


def _head_to_head_wins(group, results) -> dict:
    ids = {row.participant for row in group}
    wins = defaultdict(int)
    for r in results:
        if len(r.side_a) == 1 and len(r.side_b) == 1 and r.winner:
            a, b = r.side_a[0], r.side_b[0]
            if a in ids and b in ids:
                wins[a if r.winner == 'A' else b] += 1
    return wins


def _head_to_head(group, results) -> dict:
    """Win percentage in matches among the tied teams, or {} when some of them
    never met: a team must not gain or lose from matches it was not given."""
    ids = {row.participant for row in group}
    played, won, met = defaultdict(int), defaultdict(int), set()
    for r in results:
        if len(r.side_a) != 1 or len(r.side_b) != 1 or not r.winner:
            continue
        a, b = r.side_a[0], r.side_b[0]
        if a in ids and b in ids:
            met.add(frozenset((a, b)))
            played[a] += 1
            played[b] += 1
            won[a if r.winner == 'A' else b] += 1
    if len(met) < len(ids) * (len(ids) - 1) // 2:
        return {}
    return {p: Fraction(won[p], played[p]) for p in ids}


def _split(group, key):
    out = defaultdict(list)
    for row in group:
        out[key(row)].append(row)
    return [out[k] for k in sorted(out, reverse=True)]


# What an organizer can choose, in words for the note, and for the rules.
CRITERIA = {
    'diff': ('point differential', 'Point differential (points scored minus points conceded)'),
    'h2h': ('head-to-head', 'Head-to-head record among the tied teams'),
    'scored': ('total points scored', 'Total points scored'),
    'conceded': ('fewest points conceded', 'Fewest points conceded'),
    'record': ('win-loss record', 'Win-loss record'),
}
# Earlier rules, kept only so that events already under way are not changed.
LEGACY = {
    'h2h_wins': ('head-to-head', 'Head-to-head wins among the tied teams'),
    'wins': ('most wins', 'Most wins'),
}
PRIMARY = {
    BASIS_RECORD: ('win-loss record', ['Win-loss record (win percentage, so uneven numbers of matches compare fairly)']),
    BASIS_WINS: ('most wins, then fewest losses', ['Most wins', 'Fewest losses']),
    BASIS_POINTS: ('total points scored', ['Most points scored']),
}
DEFAULT_TIEBREAKERS = {BASIS_RECORD: ['diff', 'h2h', 'scored'], BASIS_WINS: ['diff', 'h2h', 'scored'],
                       BASIS_POINTS: ['record', 'diff', 'h2h']}
# A tiebreaker that repeats the primary method could never separate anyone.
REPEATS = {BASIS_RECORD: {'record'}, BASIS_WINS: {'record', 'wins'}, BASIS_POINTS: {'scored'}}


def tiebreak_order(basis, chosen=None, team_format=True) -> list[str]:
    """The tiebreakers that really apply, in order, without repeats."""
    chosen = DEFAULT_TIEBREAKERS[basis] if chosen is None else chosen
    known = [k for k in dict.fromkeys(chosen) if k in CRITERIA or k in LEGACY]
    return [k for k in known if k not in REPEATS[basis] and (team_format or not k.startswith('h2h'))]


def _words(key):
    return CRITERIA.get(key) or LEGACY[key]


def ranking_rules(basis, chosen=None, team_format=True) -> list[str]:
    """Every step, in order, as shown to organizers and participants."""
    return PRIMARY[basis][1] + [_words(k)[1] for k in tiebreak_order(basis, chosen, team_format)] + ['Director decision']


def ranking_sentence(basis, chosen=None, team_format=True) -> str:
    names = [_words(k)[0] for k in tiebreak_order(basis, chosen, team_format)]
    ties = f"Ties are broken by {', then '.join(names)}." if names else 'There are no tiebreakers.'
    return f'Ranked by {PRIMARY[basis][0]}. {ties} Anything still tied is decided by the director.'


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


def compute_standings(participants, results: list[MatchResult], basis: str = BASIS_RECORD,
                      overrides: list[list] | None = None, tiebreakers: list[str] | None = None,
                      team_format: bool | None = None) -> list[StandingRow]:
    """Return rows in rank order. ``tiebreakers`` are the organizer's choices (None
    means the defaults). ``overrides`` are director-supplied orders for groups the
    rules could not separate: a plain list, or {'order', 'record'} which stops
    counting when a tied record changes."""
    rows = list(tally(participants, results).values())
    if team_format is None:
        team_format = all(len(r.side_a) == 1 and len(r.side_b) == 1 for r in results)

    primary = {BASIS_RECORD: lambda r: r.win_pct, BASIS_WINS: lambda r: (r.wins, -r.losses),
               BASIS_POINTS: lambda r: r.points_for}[basis]

    def h2h(group):
        table = _head_to_head(group, results)
        return lambda r: table.get(r.participant, 0)

    def h2h_wins(group):
        table = _head_to_head_wins(group, results)
        return lambda r: table[r.participant]

    keys = {
        'diff': lambda g: (lambda r: r.diff), 'scored': lambda g: (lambda r: r.points_for),
        'conceded': lambda g: (lambda r: -r.points_against), 'record': lambda g: (lambda r: r.win_pct),
        'wins': lambda g: (lambda r: r.wins), 'h2h': h2h, 'h2h_wins': h2h_wins,
    }
    steps = tiebreak_order(basis, tiebreakers, team_format)

    def resolve(group, used=(), spent=frozenset()):
        """Split by the first rule that separates anyone, then start again inside each
        smaller group: head-to-head between two teams can settle what three could not."""
        if len(group) == 1:
            group[0].tiebreak_note = ', then '.join(used)
            return [group]
        for name in steps:
            if name in spent:
                continue
            if name in LEGACY:
                spent = spent | {name}      # the earlier rules looked once only
            parts = _split(group, keys[name](group))
            if len(parts) > 1:
                word = _words(name)[0]
                notes = used if word in used else used + (word,)
                return [g for part in parts for g in resolve(part, notes, spent)]
        return [group]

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
