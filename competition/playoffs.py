"""Single-elimination playoff seeding and bracket helpers."""
from __future__ import annotations

import math

VALID_SIZES = (2, 4, 8)


def first_round_pairs(size: int) -> list[tuple[int, int]]:
    """Seed pairs in bracket order so the top two seeds can only meet in the final."""
    if size not in VALID_SIZES:
        raise ValueError(f"Playoff size must be one of {VALID_SIZES}")
    order = [1]
    while len(order) < size:
        m = len(order) * 2 + 1
        order = [x for s in order for x in (s, m - s)]
    return [(order[i], order[i + 1]) for i in range(0, size, 2)]


def round_count(size: int) -> int:
    return int(math.log2(size))


def round_name(size: int, round_no: int) -> str:
    remaining = size // (2 ** (round_no - 1))
    return {2: 'Final', 4: 'Semifinal', 8: 'Quarterfinal'}.get(remaining, f'Round {round_no}')


def next_position(round_no: int, position: int) -> tuple[int, int, str]:
    """Where the winner of (round, position) goes: (round, position, side)."""
    return round_no + 1, position // 2, 'A' if position % 2 == 0 else 'B'


def qualification_tie(rows, size: int):
    """Return the participants in an unresolved tie that straddles the cut line,
    or None. ``rows`` are StandingRow objects in rank order."""
    if size >= len(rows):
        return None
    inside, outside = rows[size - 1], rows[size]
    if inside.unresolved and outside.unresolved and outside.participant in inside.tied_with:
        return inside.tied_with
    return None


def seeding_ties(rows, size: int):
    """Unresolved ties among qualifiers (they affect seed order, not entry)."""
    groups = []
    for row in rows[:size]:
        if row.unresolved and row.tied_with not in groups:
            groups.append(row.tied_with)
    return groups
