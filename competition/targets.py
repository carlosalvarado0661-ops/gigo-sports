"""Match-count targets and court/time capacity.

A *participant* is whatever earns standings: a team in fixed doubles, a
single player in a scramble. ``per_match`` is how many participants one match
uses: 2 teams, or 4 scramble players.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

RULE_COUNT = 'count'      # N matches against available opponents
RULE_RR_ONCE = 'rr1'      # every opponent once
RULE_RR_TWICE = 'rr2'     # every opponent twice
RULE_ROTATION = 'rotation'  # scramble: every player partners every other once


def plural(n: int, word: str) -> str:
    if n == 1:
        return f"{n} {word}"
    suffix = 'es' if word.endswith(('ch', 'sh', 's', 'x')) else 's'
    return f"{n} {word}{suffix}"


def distribution_for_total(participants: int, total: int, per_match: int) -> dict[int, int]:
    """Spread ``total`` matches as evenly as possible.

    Returns {matches_played: number_of_participants}.
    """
    units = total * per_match
    base, extra = divmod(units, participants)
    dist = {}
    if extra:
        dist[base + 1] = extra
    if participants - extra:
        dist[base] = participants - extra
    return dist


def describe_distribution(dist: dict[int, int], noun: str) -> str:
    parts = []
    for matches in sorted(dist, reverse=True):
        count = dist[matches]
        verb = 'plays' if count == 1 else 'play'
        parts.append(f"{plural(count, noun)} {verb} {plural(matches, 'match')}")
    return ', '.join(parts)


def _matches_word(n: int) -> str:
    return f"{n} match" if n == 1 else f"{n} matches"


@dataclass
class TargetAnalysis:
    participants: int
    per_match: int
    noun: str
    rule: str
    requested_per: int | None
    requested_total: int | None
    status: str = 'ok'            # ok | needs_choice | conflict | invalid
    total: int | None = None      # resolved number of matches to schedule
    distribution: dict = field(default_factory=dict)
    summary: str = ''
    messages: list = field(default_factory=list)
    choices: list = field(default_factory=list)
    chosen: str = ''

    @property
    def ready(self) -> bool:
        return self.status == 'ok' and self.total is not None

    def as_dict(self) -> dict:
        return {
            'participants': self.participants,
            'noun': self.noun,
            'rule': self.rule,
            'status': self.status,
            'total': self.total,
            'distribution': {str(k): v for k, v in sorted(self.distribution.items(), reverse=True)},
            'distribution_text': describe_distribution(self.distribution, self.noun) if self.distribution else '',
            'summary': self.summary,
            'messages': list(self.messages),
            'choices': list(self.choices),
            'chosen': self.chosen,
            'ready': self.ready,
        }


def analyze_targets(participants: int, per_entry: int | None = None, total: int | None = None,
                    rule: str = RULE_COUNT, per_match: int = 2, choice: str = '',
                    noun: str = 'team') -> TargetAnalysis:
    """Explain how matches-per-participant and total matches relate.

    ``choice`` records the director's decision when the numbers do not divide
    evenly or conflict: 'down', 'up', 'accept', 'use_per' or 'use_total'.
    """
    a = TargetAnalysis(participants, per_match, noun, rule, per_entry, total, chosen=choice or '')
    n = participants
    nouns = noun + 's'
    if n < per_match:
        a.status = 'invalid'
        a.summary = f"Need at least {per_match} {nouns} on the roster to schedule a match (have {n})."
        return a

    if rule in (RULE_RR_ONCE, RULE_RR_TWICE):
        cycles = 1 if rule == RULE_RR_ONCE else 2
        if per_match != 2:
            a.status = 'invalid'
            a.summary = "Every-opponent rules apply to fixed teams. Scrambles use the partner rotation rule."
            return a
        a.total = cycles * n * (n - 1) // 2
        a.distribution = {cycles * (n - 1): n}
        times = 'once' if cycles == 1 else 'twice'
        a.summary = (f"Every {noun} plays every other {noun} {times}: {n} {nouns} → "
                     f"{_matches_word(a.total)}, {cycles * (n - 1)} per {noun}.")
        return a

    if rule == RULE_ROTATION:
        a.status = 'invalid'
        a.summary = "Partner rotation is analysed by the rotation planner."
        return a

    if per_entry is not None and per_entry < 1:
        a.status = 'invalid'
        a.summary = f"Matches per {noun} must be at least 1."
        return a
    if total is not None and total < 1:
        a.status = 'invalid'
        a.summary = "Total matches must be at least 1."
        return a
    if per_entry is None and total is None:
        a.status = 'invalid'
        a.summary = f"Enter matches per {noun}, total matches for the meeting, or both."
        return a

    def even_choice(key, label, t):
        return {'key': key, 'label': label, 'total': t,
                'distribution_text': describe_distribution(distribution_for_total(n, t, per_match), noun)}

    # --- per participant only -------------------------------------------
    if per_entry is not None and total is None:
        units = n * per_entry
        if units % per_match == 0:
            a.total = units // per_match
            a.distribution = {per_entry: n}
            a.summary = (f"{n} {nouns} × {per_entry} each ÷ {per_match} {nouns} per match = "
                         f"{_matches_word(a.total)}.")
            return a
        down, up = units // per_match, units // per_match + 1
        a.summary = (f"{n} {nouns} × {per_entry} each = {units} {noun} appearances, which does not divide "
                     f"by {per_match} {nouns} per match. Not every {noun} can play exactly {per_entry}.")
        a.choices = [even_choice('down', f"Schedule {_matches_word(down)}", down),
                     even_choice('up', f"Schedule {_matches_word(up)}", up)]
        return _apply_choice(a, n, per_match, {'down': down, 'up': up})

    # --- total only ------------------------------------------------------
    if total is not None and per_entry is None:
        units = total * per_match
        a.distribution = distribution_for_total(n, total, per_match)
        if units % n == 0:
            a.total = total
            a.summary = (f"{_matches_word(total)} × {per_match} {nouns} per match ÷ {n} {nouns} = "
                         f"{units // n} per {noun}.")
            return a
        step = n // math.gcd(n, per_match)
        lower = (total // step) * step
        higher = lower + step
        a.summary = (f"{_matches_word(total)} cannot be shared evenly by {n} {nouns}: "
                     f"{describe_distribution(a.distribution, noun)}.")
        a.choices = [{'key': 'accept', 'label': f"Keep {_matches_word(total)} (uneven)", 'total': total,
                      'distribution_text': describe_distribution(a.distribution, noun)}]
        if lower > 0:
            a.choices.append(even_choice('down', f"Use {_matches_word(lower)} (even)", lower))
        a.choices.append(even_choice('up', f"Use {_matches_word(higher)} (even)", higher))
        return _apply_choice(a, n, per_match, {'accept': total, 'down': lower if lower > 0 else None,
                                               'up': higher})

    # --- both --------------------------------------------------------------
    units = n * per_entry
    needed_exact = units / per_match
    if units % per_match == 0 and units // per_match == total:
        a.total = total
        a.distribution = {per_entry: n}
        a.summary = (f"Consistent: {n} {nouns} × {per_entry} each ÷ {per_match} = "
                     f"{_matches_word(total)}.")
        return a
    a.status = 'conflict'
    if units % per_match == 0:
        need_txt = f"that needs {_matches_word(units // per_match)}, not {total}"
    else:
        need_txt = f"that would need {needed_exact:g} matches, which is not a whole number"
    with_total = distribution_for_total(n, total, per_match)
    a.summary = (f"Targets conflict: {n} {nouns} × {per_entry} matches each = {units} {noun} appearances. "
                 f"Each match uses {per_match} {nouns}, so {need_txt}.")
    a.messages.append(f"With {_matches_word(total)} there are {total * per_match} {noun} appearances: "
                      f"{describe_distribution(with_total, noun)}.")
    use_per_total = units // per_match
    a.choices = [
        even_choice('use_per', f"Give every {noun} {per_entry} ({_matches_word(use_per_total)})", use_per_total),
        {'key': 'use_total', 'label': f"Keep {_matches_word(total)}", 'total': total,
         'distribution_text': describe_distribution(with_total, noun)},
    ]
    return _apply_choice(a, n, per_match, {'use_per': use_per_total, 'use_total': total}, conflict=True)


def _apply_choice(a: TargetAnalysis, n: int, per_match: int, options: dict, conflict=False) -> TargetAnalysis:
    chosen_total = options.get(a.chosen)
    if chosen_total:
        a.total = chosen_total
        a.distribution = distribution_for_total(n, chosen_total, per_match)
        a.status = 'ok'
        a.messages.append(f"Director's choice: {_matches_word(chosen_total)} — "
                          f"{describe_distribution(a.distribution, a.noun)}.")
    else:
        a.status = 'conflict' if conflict else 'needs_choice'
        a.chosen = ''
    return a


def rematch_note(participants: int, max_matches: int, noun: str, policy: str) -> str | None:
    """Warn when a participant must face someone again."""
    distinct = participants - 1
    if max_matches > distinct and policy != 'allow':
        return (f"Each {noun} has only {distinct} possible opponent{'s' if distinct != 1 else ''}, "
                f"so playing {max_matches} means at least {max_matches - distinct} rematch"
                f"{'es' if max_matches - distinct != 1 else ''} per {noun}.")
    return None


# --------------------------------------------------------------------------
# Capacity
# --------------------------------------------------------------------------

def slot_count(window_minutes: int, slot_minutes: int) -> int:
    if slot_minutes <= 0:
        return 0
    return max(0, window_minutes // slot_minutes)


def rest_slots(rest_minutes: int, slot_minutes: int) -> int:
    """Whole slots a participant must sit between matches."""
    if rest_minutes <= 0 or slot_minutes <= 0:
        return 0
    return math.ceil(rest_minutes / slot_minutes)


def slots_needed_for(matches: int, rest: int) -> int:
    if matches <= 0:
        return 0
    return matches + (matches - 1) * rest


@dataclass
class CapacityAnalysis:
    slots: int
    courts: int
    parallel: int
    capacity: int
    total: int
    fits: bool
    issues: list = field(default_factory=list)
    suggestions: list = field(default_factory=list)  # dicts with kind/text/value

    def as_dict(self):
        return {'slots': self.slots, 'courts': self.courts, 'parallel': self.parallel,
                'capacity': self.capacity, 'total': self.total, 'fits': self.fits,
                'issues': list(self.issues), 'suggestions': list(self.suggestions)}


def analyze_capacity(total_matches: int, courts: int, window_minutes: int, slot_minutes: int,
                     rest_minutes: int = 0, max_per_participant: int = 0,
                     max_parallel: int | None = None, noun: str = 'team') -> CapacityAnalysis:
    """Check whether the matches fit the courts and the time window.

    ``max_parallel`` is the most matches that can run at once because of the
    roster (e.g. 4 teams can only fill 2 courts at a time).
    Suggestions carry machine-readable values: extra minutes, extra courts,
    reduced match count or reduced rest.
    """
    slots = slot_count(window_minutes, slot_minutes)
    parallel = courts if max_parallel is None else max(0, min(courts, max_parallel))
    capacity = slots * parallel
    cap = CapacityAnalysis(slots, courts, parallel, capacity, total_matches, True)

    if slots == 0:
        cap.fits = False
        cap.issues.append(f"The time window ({window_minutes} min) is shorter than one "
                          f"{slot_minutes}-minute match slot.")
        cap.suggestions.append({'kind': 'extend', 'minutes': slot_minutes - window_minutes,
                                'text': f"Extend the window by {slot_minutes - window_minutes} minutes."})
        return cap

    if total_matches > capacity and parallel > 0:
        cap.fits = False
        need_slots = math.ceil(total_matches / parallel)
        extra_minutes = (need_slots - slots) * slot_minutes
        if parallel < courts:
            cap.issues.append(
                f"Only {plural(parallel, 'match')} can run at once (each {noun} plays one match at a time), "
                f"so {_matches_word(total_matches)} need {need_slots} slots; the window has {slots}.")
        else:
            cap.issues.append(
                f"{_matches_word(total_matches)} need {need_slots} slots on {plural(courts, 'court')}, "
                f"but {window_minutes} minutes ÷ {slot_minutes}-minute slots = {slots} slots "
                f"({capacity} match capacity).")
        cap.suggestions.append({'kind': 'extend', 'minutes': extra_minutes,
                                'text': f"Extend the time window by {extra_minutes} minutes."})
        if max_parallel is None or courts < max_parallel:
            need_courts = math.ceil(total_matches / slots)
            limit = max_parallel if max_parallel is not None else need_courts
            if need_courts <= limit:
                cap.suggestions.append({'kind': 'courts', 'courts': need_courts,
                                        'text': f"Use {plural(need_courts, 'court')} instead of {courts}."})
        cap.suggestions.append({'kind': 'reduce', 'matches': capacity,
                                'text': f"Reduce the meeting to {_matches_word(capacity)}."})

    rs = rest_slots(rest_minutes, slot_minutes)
    if max_per_participant > 0:
        need = slots_needed_for(max_per_participant, rs)
        if need > slots:
            cap.fits = False
            rest_txt = f" with {rest_minutes} minutes' rest between them" if rest_minutes else ""
            cap.issues.append(
                f"A {noun} with {_matches_word(max_per_participant)}{rest_txt} needs {need} slots "
                f"({need * slot_minutes} min); the window has {slots}.")
            cap.suggestions.append({'kind': 'extend', 'minutes': (need - slots) * slot_minutes,
                                    'text': f"Extend the time window by {(need - slots) * slot_minutes} minutes."})
            if rs and max_per_participant > 1:
                fit_rest = (slots - max_per_participant) // (max_per_participant - 1)
                if fit_rest >= 0:
                    minutes = fit_rest * slot_minutes
                    cap.suggestions.append({'kind': 'rest', 'minutes': minutes,
                                            'text': f"Reduce the rest period to {minutes} minutes."})
    return cap
