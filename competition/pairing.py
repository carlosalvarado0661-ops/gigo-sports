"""Choose who plays whom (fixed teams)."""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Hashable, Iterable

POLICY_ALLOW = 'allow'            # rematches are fine
POLICY_AVOID_MEETING = 'avoid_meeting'  # no repeat inside this meeting if avoidable
POLICY_AVOID_LEAGUE = 'avoid_league'    # also prefer opponents not met in earlier meetings


def pair_key(a, b) -> frozenset:
    return frozenset((a, b))


def round_robin_rounds(participants: list, cycles: int = 1) -> list[list[tuple]]:
    """Circle-method round robin. Each round is a list of (a, b) pairs.

    With an odd count one participant sits out each round. ``cycles=2`` plays
    the whole round robin twice (home/away swapped for variety).
    """
    players = list(participants)
    if len(players) < 2:
        return []
    if len(players) % 2:
        players.append(None)
    n = len(players)
    rounds = []
    for cycle in range(cycles):
        rot = players[:]
        for _ in range(n - 1):
            pairs = []
            for i in range(n // 2):
                a, b = rot[i], rot[n - 1 - i]
                if a is None or b is None:
                    continue
                pairs.append((b, a) if cycle % 2 else (a, b))
            rounds.append(pairs)
            rot = [rot[0]] + [rot[-1]] + rot[1:-1]
    return rounds


@dataclass
class PairingResult:
    matchups: list = field(default_factory=list)   # list of (a, b)
    assigned: dict = field(default_factory=dict)   # participant -> matches
    repeats_in_meeting: int = 0
    repeats_with_history: int = 0
    unmet: dict = field(default_factory=dict)      # participant -> matches still missing
    warnings: list = field(default_factory=list)


def choose_matchups(participants: list, targets: dict, history: dict | None = None,
                    policy: str = POLICY_AVOID_MEETING, required: Iterable[tuple] = (),
                    seed: int = 0, attempts: int = 80, played: Counter | None = None) -> PairingResult:
    """Build matchups so each participant reaches its target count.

    ``targets`` maps participant -> number of matches. ``history`` maps
    frozenset({a, b}) -> times they already met in earlier meetings.
    Required pairings are always included first. ``played`` counts pairs that
    already met in this meeting, so they are not repeated or required again.
    """
    history = history or {}
    played = Counter(played or {})
    left, still = Counter(played), []
    for a, b in required:
        if left[pair_key(a, b)] > 0:
            left[pair_key(a, b)] -= 1
        else:
            still.append((a, b))
    required = still
    best: PairingResult | None = None
    best_score = None

    for attempt in range(attempts):
        rng = random.Random(seed * 7919 + attempt)
        remaining = {p: int(targets.get(p, 0)) for p in participants}
        meet = Counter(played)
        result = PairingResult()
        for a, b in required:
            result.matchups.append((a, b))
            meet[pair_key(a, b)] += 1
            remaining[a] = remaining.get(a, 0) - 1
            remaining[b] = remaining.get(b, 0) - 1
        jitter = {p: rng.random() for p in participants}

        while True:
            open_ = [p for p in participants if remaining[p] > 0]
            if len(open_) < 2:
                break
            a = max(open_, key=lambda p: (remaining[p], jitter[p] if attempt else -participants.index(p)))

            def cost(b, a=a):
                k = pair_key(a, b)
                c = meet[k] * (1 if policy == POLICY_ALLOW else 100)
                if policy == POLICY_AVOID_LEAGUE:
                    c += history.get(k, 0) * 10
                return (c, -remaining[b], rng.random() if attempt else participants.index(b))

            b = min((p for p in open_ if p != a), key=cost)
            result.matchups.append((a, b))
            meet[pair_key(a, b)] += 1
            remaining[a] -= 1
            remaining[b] -= 1

        result.unmet = {p: r for p, r in remaining.items() if r > 0}
        result.repeats_in_meeting = sum(c - 1 for c in meet.values() if c > 1)
        result.repeats_with_history = sum(1 for k in {pair_key(*m) for m in result.matchups} if history.get(k, 0) > 0)
        score = (sum(result.unmet.values()), result.repeats_in_meeting,
                 result.repeats_with_history if policy == POLICY_AVOID_LEAGUE else 0)
        if best_score is None or score < best_score:
            best, best_score = result, score
        if score == (0, 0, 0):
            break

    assigned = Counter()
    for a, b in best.matchups:
        assigned[a] += 1
        assigned[b] += 1
    best.assigned = {p: assigned.get(p, 0) for p in participants}
    for p in participants:
        if assigned.get(p, 0) > targets.get(p, 0):
            best.warnings.append(('over', p, assigned[p], targets.get(p, 0)))
    if best.unmet:
        best.warnings.append(('unmet', best.unmet))
    if best.repeats_in_meeting and policy != POLICY_ALLOW:
        best.warnings.append(('repeats', best.repeats_in_meeting))
    return best


def order_into_rounds(matchups: list[tuple[Hashable, Hashable]]) -> list[int]:
    """Greedy edge colouring: give each matchup a round hint so matches that
    can share a time slot are grouped. Returns a hint per matchup."""
    hints = []
    used: dict[int, set] = {}
    for a, b in matchups:
        r = 0
        while a in used.get(r, set()) or b in used.get(r, set()):
            r += 1
        used.setdefault(r, set()).update((a, b))
        hints.append(r)
    return hints
