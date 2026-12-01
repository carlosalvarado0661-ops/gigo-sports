"""Place matches on courts and time slots.

Every match carries a set of *conflict keys*: the teams/players taking part
and the individual people behind them. Two matches that share any key can
never be in the same slot, and a key must rest ``rest_slots`` slots between
its matches. Because people are keys, a player entered in two divisions can
never be double-booked.
"""
from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Hashable


@dataclass
class MatchSpec:
    key: Hashable
    keys: frozenset
    round_hint: int = 0
    fixed_slot: int | None = None     # already-played or locked matches
    fixed_court: int | None = None


@dataclass
class ScheduleResult:
    placements: dict = field(default_factory=dict)   # key -> (slot, court)
    unplaced: list = field(default_factory=list)      # keys that could not fit
    last_slot: int = -1

    @property
    def complete(self) -> bool:
        return not self.unplaced


def _rest_ok(slots_for_key: list[int], slot: int, rest_slots: int) -> bool:
    return all(abs(slot - t) > rest_slots for t in slots_for_key)


def assign_slots(specs: list[MatchSpec], courts: int, slots: int, rest_slots: int = 0,
                 seed: int = 0, attempts: int = 150, busy_slots: dict | None = None,
                 busy_courts: dict | None = None) -> ScheduleResult:
    """Greedy slot-by-slot packing with deterministic random restarts.

    Odd-numbered restarts ignore round hints so a poor initial grouping cannot
    trap every attempt. ``busy_slots`` and ``busy_courts`` ({slot: set}) are taken by
    other schedules. Matches that cannot fit are reported in ``unplaced`` —
    never dropped.
    """
    fixed = [s for s in specs if s.fixed_slot is not None]
    free_specs = [s for s in specs if s.fixed_slot is None]
    best: ScheduleResult | None = None
    best_score = None

    for attempt in range(max(1, attempts)):
        rng = random.Random(seed * 104729 + attempt)
        result = ScheduleResult()
        busy: dict[int, set] = defaultdict(set)
        courts_used: dict[int, set] = defaultdict(set)
        played: dict[Hashable, list[int]] = defaultdict(list)

        for slot, keys in (busy_slots or {}).items():
            busy[slot] |= keys
        for slot, taken in (busy_courts or {}).items():
            courts_used[slot] |= taken
        for s in fixed:
            court = s.fixed_court or 1
            result.placements[s.key] = (s.fixed_slot, court)
            busy[s.fixed_slot] |= s.keys
            courts_used[s.fixed_slot].add(court)
            for k in s.keys:
                played[k].append(s.fixed_slot)

        remaining = list(free_specs)
        if attempt:
            rng.shuffle(remaining)
        jitter = {s.key: (rng.random() if attempt else i) for i, s in enumerate(remaining)}
        load = Counter(k for s in remaining for k in s.keys)

        for slot in range(slots):
            free_courts = [c for c in range(1, courts + 1) if c not in courts_used[slot]]
            if not free_courts or not remaining:
                continue
            candidates = [s for s in remaining
                          if not (s.keys & busy[slot])
                          and all(_rest_ok(played[k], slot, rest_slots) for k in s.keys)]
            use_hints = attempt % 2 == 0
            candidates.sort(key=lambda s: (s.round_hint if use_hints else 0,
                                           -max(load[k] for k in s.keys), jitter[s.key]))
            used = set(busy[slot])
            chosen = []
            for s in candidates:
                if len(chosen) == len(free_courts):
                    break
                if s.keys & used:
                    continue
                chosen.append(s)
                used |= s.keys
            for s, court in zip(chosen, free_courts):
                result.placements[s.key] = (slot, court)
                busy[slot] |= s.keys
                courts_used[slot].add(court)
                for k in s.keys:
                    played[k].append(slot)
                    load[k] -= 1
                remaining.remove(s)

        result.unplaced = [s.key for s in remaining]
        result.last_slot = max((p[0] for p in result.placements.values()), default=-1)
        score = (len(result.unplaced), result.last_slot)
        if best_score is None or score < best_score:
            best, best_score = result, score
        if not result.unplaced and attempt >= 2:
            break
    return best


@dataclass
class Conflict:
    kind: str        # 'overlap' | 'court' | 'rest' | 'window'
    keys: tuple
    slot: int | None
    detail: str = ''
    shared: frozenset = frozenset()


def find_conflicts(placed: list[tuple[Hashable, frozenset, int | None, int | None]],
                   courts: int, slots: int, rest_slots: int = 0) -> list[Conflict]:
    """Validate a hand-edited schedule.

    ``placed`` is a list of (match_key, conflict_keys, slot, court).
    """
    conflicts: list[Conflict] = []
    by_slot = defaultdict(list)
    for key, keys, slot, court in placed:
        if slot is None:
            continue
        by_slot[slot].append((key, keys, court))
        if slot >= slots or slot < 0:
            conflicts.append(Conflict('window', (key,), slot, 'outside the time window'))
        if court is not None and (court < 1 or court > courts):
            conflicts.append(Conflict('court', (key,), slot, f'court {court} is not available'))
    for slot, items in by_slot.items():
        seen_court = {}
        for key, keys, court in items:
            if court is not None:
                if court in seen_court:
                    conflicts.append(Conflict('court', (seen_court[court], key), slot,
                                              f'two matches on court {court}'))
                else:
                    seen_court[court] = key
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                shared = items[i][1] & items[j][1]
                if shared:
                    conflicts.append(Conflict('overlap', (items[i][0], items[j][0]), slot,
                                              'same participant in two matches', frozenset(shared)))
    if rest_slots:
        key_slots = defaultdict(list)
        for key, keys, slot, court in placed:
            if slot is None:
                continue
            for k in keys:
                key_slots[k].append((slot, key))
        reported = set()
        for k, lst in key_slots.items():
            lst.sort()
            for (s1, m1), (s2, m2) in zip(lst, lst[1:]):
                if 0 < s2 - s1 <= rest_slots and (m1, m2) not in reported:
                    reported.add((m1, m2))
                    conflicts.append(Conflict('rest', (m1, m2), s2, 'not enough rest between matches'))
    return conflicts
