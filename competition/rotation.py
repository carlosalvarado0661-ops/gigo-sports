"""Scramble (rotating-partner) rounds.

A complete partner rotation means every player partners every other player
exactly once. Each round is a perfect set of partnerships; two partnerships
make a match. That works only when the player count leaves a remainder of 0
or 1 when divided by 4:

- n % 4 == 0: n - 1 rounds, nobody sits out.
- n % 4 == 1: n rounds, one player sits out each round.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass, field

from .pairing import pair_key, round_robin_rounds


@dataclass
class ScrambleRound:
    matches: list = field(default_factory=list)   # [((a, b), (c, d)), ...]
    sitting_out: list = field(default_factory=list)


def can_fully_rotate(n: int) -> bool:
    return n >= 4 and n % 4 in (0, 1)


def rotation_round_count(n: int) -> int:
    return n - 1 if n % 4 == 0 else n


def _group_pairs(pairs: list[tuple], opponents: Counter, rng: random.Random, tries: int = 30) -> list:
    """Combine partnerships two at a time into matches, preferring new opponents."""
    best, best_cost = None, None
    for t in range(tries):
        pool = pairs[:]
        if t:
            rng.shuffle(pool)
        matches, cost = [], 0
        while len(pool) >= 2:
            p = pool.pop(0)
            def c(q, p=p):
                return sum(opponents[pair_key(x, y)] for x in p for y in q)
            q = min(pool, key=c)
            cost += c(q)
            pool.remove(q)
            matches.append((p, q))
        if best_cost is None or cost < best_cost:
            best, best_cost = matches, cost
        if cost == 0:
            break
    for p, q in best:
        for x in p:
            for y in q:
                opponents[pair_key(x, y)] += 1
    return best


def full_partner_rotation(players: list, seed: int = 0) -> list[ScrambleRound]:
    """Every player partners every other player exactly once."""
    n = len(players)
    if not can_fully_rotate(n):
        raise ValueError(f"A complete partner rotation is impossible with {n} players.")
    rng = random.Random(seed)
    base = list(players) + ([None] if n % 2 else [])
    rounds = []
    opponents = Counter()
    for pairs in round_robin_rounds(base):
        # round_robin_rounds already drops pairs with None, so find who sits out
        in_round = {x for pr in pairs for x in pr}
        out = [p for p in players if p not in in_round]
        rounds.append(ScrambleRound(_group_pairs(pairs, opponents, rng), out))
    return rounds


def remaining_rotation(players: list, done: list, seed: int = 0) -> tuple[list[ScrambleRound], list[tuple]]:
    """The part of a full rotation still to play after ``done`` partnerships.

    Returns (rounds, partnerships that no longer fit in a match).
    """
    done = {pair_key(*p) for p in done}
    rounds, loose = [], []
    for rnd in full_partner_rotation(players, seed):
        keep = []
        for a, b in rnd.matches:
            todo = [p for p in (a, b) if pair_key(*p) not in done]
            if len(todo) == 2:
                keep.append((a, b))
            else:
                loose += todo
        if keep:
            rounds.append(ScrambleRound(keep, rnd.sitting_out))
    unmatched = []
    while loose:            # their original opponents already played: pair them with each other
        a = loose.pop(0)
        b = next((p for p in loose if not set(a) & set(p)), None)
        if b is None:
            unmatched.append(a)
        else:
            loose.remove(b)
            rounds.append(ScrambleRound([(a, b)], [p for p in players if p not in a + b]))
    return rounds, unmatched


def scramble_matches(players: list, total_matches: int, courts_per_round: int | None = None,
                     partner_history: Counter | None = None, opponent_history: Counter | None = None,
                     seed: int = 0, played: Counter | None = None) -> list[ScrambleRound]:
    """Build ``total_matches`` scramble matches, spreading play evenly and
    preferring partners and opponents a player has not had yet. ``played`` is how
    many matches each player already has in this meeting."""
    n = len(players)
    if n < 4 or total_matches <= 0:
        return []
    rng = random.Random(seed)
    partners = Counter(partner_history or {})
    opponents = Counter(opponent_history or {})
    games = Counter({p: (played or {}).get(p, 0) for p in players})
    per_round = n // 4
    if courts_per_round:
        per_round = max(1, min(per_round, courts_per_round))
    rounds, made = [], 0
    while made < total_matches:
        k = min(per_round, total_matches - made)
        order = sorted(players, key=lambda p: (games[p], rng.random()))
        chosen = order[:4 * k]
        sitting = [p for p in players if p not in chosen]
        best_pairs, best_cost = None, None
        for _ in range(40):
            pool = chosen[:]
            rng.shuffle(pool)
            pairs, cost = [], 0
            while pool:
                a = pool.pop(0)
                b = min(pool, key=lambda x: (partners[pair_key(a, x)], rng.random()))
                cost += partners[pair_key(a, b)]
                pool.remove(b)
                pairs.append((a, b))
            if best_cost is None or cost < best_cost:
                best_pairs, best_cost = pairs, cost
            if cost == 0:
                break
        for a, b in best_pairs:
            partners[pair_key(a, b)] += 1
        matches = _group_pairs(best_pairs, opponents, rng)
        for m in matches:
            for side in m:
                for p in side:
                    games[p] += 1
        rounds.append(ScrambleRound(matches, sitting))
        made += len(matches)
    return rounds


@dataclass
class RotationCheck:
    players: int
    possible: bool
    rounds: int
    matches_per_round: int
    slots_needed: int
    slots_available: int
    messages: list = field(default_factory=list)
    suggestions: list = field(default_factory=list)

    @property
    def fits(self) -> bool:
        return self.possible and self.slots_needed <= self.slots_available

    def as_dict(self):
        return {'players': self.players, 'possible': self.possible, 'fits': self.fits,
                'rounds': self.rounds, 'matches_per_round': self.matches_per_round,
                'total': self.rounds * self.matches_per_round,
                'slots_needed': self.slots_needed, 'slots_available': self.slots_available,
                'messages': list(self.messages), 'suggestions': list(self.suggestions)}


def check_rotation(n: int, courts: int, slots: int, slot_minutes: int) -> RotationCheck:
    """Explain whether a complete partner rotation fits the roster and time."""
    if not can_fully_rotate(n):
        lower = next((m for m in range(n - 1, 3, -1) if can_fully_rotate(m)), None)
        higher = next(m for m in range(max(n + 1, 4), n + 8) if can_fully_rotate(m))
        chk = RotationCheck(n, False, 0, 0, 0, slots)
        partnerships = n * (n - 1) // 2
        chk.messages.append(
            f"A complete rotation is impossible with {n} players. They form {partnerships} partnerships, "
            f"and each round must split everyone (or everyone but one) into matches of two partnerships. "
            f"That only works when the player count divided by 4 leaves 0 or 1 (4, 5, 8, 9, 12, 13 …).")
        if lower:
            chk.suggestions.append({'kind': 'roster', 'players': lower,
                                    'text': f"Use {lower} players ({n - lower} fewer)."})
        chk.suggestions.append({'kind': 'roster', 'players': higher,
                                'text': f"Use {higher} players ({higher - n} more)."})
        chk.suggestions.append({'kind': 'partial', 'text': "Or set a number of matches per player "
                                                           "and accept a partial rotation."})
        return chk
    rounds = rotation_round_count(n)
    per_round = n // 4
    slots_per_round = math.ceil(per_round / max(1, courts))
    needed = rounds * slots_per_round
    chk = RotationCheck(n, True, rounds, per_round, needed, slots)
    chk.messages.append(
        f"{n} players: {rounds} rounds × {per_round} match{'es' if per_round != 1 else ''} = "
        f"{rounds * per_round} matches; each player partners all {n - 1} others once"
        + (" and sits out one round." if n % 4 == 1 else "."))
    if courts < per_round:
        chk.messages.append(f"Each round needs {per_round} courts; with {courts} a round takes "
                            f"{slots_per_round} slots.")
    if needed > slots:
        chk.messages.append(f"The rotation needs {needed} slots ({needed * slot_minutes} min) but the "
                            f"window has {slots} ({slots * slot_minutes} min).")
        chk.suggestions.append({'kind': 'extend', 'minutes': (needed - slots) * slot_minutes,
                                'text': f"Extend the time window by {(needed - slots) * slot_minutes} minutes."})
        if courts < per_round and rounds <= slots:
            chk.suggestions.append({'kind': 'courts', 'courts': per_round,
                                    'text': f"Use {per_round} courts so each round takes one slot."})
    return chk
