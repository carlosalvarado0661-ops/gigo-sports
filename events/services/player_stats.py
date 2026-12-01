"""A player's own record across every league and tournament.

Computed from the current match rows each time, so a corrected score is never
counted twice. The lineup saved with each match decides who took part, which
covers fixed teams, scrambles and substitutions alike.

Forfeits follow the standings policy: a win for the side that was there and a
loss for the side that forfeited. In a scramble, the partner left behind by a
withdrawal gets neither. Byes, cancelled and unplayed matches never count.
"""
from dataclasses import dataclass

from ..models import Entry, Match
from .standings import left_behind


@dataclass
class PlayerStats:
    wins: int = 0
    losses: int = 0

    @property
    def played(self):
        return self.wins + self.losses

    @property
    def win_percent(self):
        return int(100 * self.wins / self.played + 0.5) if self.played else None

    @property
    def win_percent_label(self):
        return '—' if self.win_percent is None else f'{self.win_percent}%'


def stats_for(user) -> PlayerStats:
    stats = PlayerStats()
    matches = (Match.objects.filter(lineup__user=user, status__in=Match.DONE_STATUSES).distinct()
               .select_related('division').prefetch_related('lineup'))
    entries_by_division = {}
    for m in matches:
        winner = m.winner_side
        if winner is None:
            continue
        mine = next(l for l in m.lineup.all() if l.user_id == user.pk)
        if mine.side == winner:
            stats.wins += 1
            continue
        if m.status == Match.FORFEIT and m.division.is_scramble:
            if m.division_id not in entries_by_division:
                entries_by_division[m.division_id] = {
                    e.pk: e for e in Entry.objects.filter(division_id=m.division_id)}
            if mine.entry_id in left_behind(m, m.division, entries_by_division[m.division_id]):
                continue
        stats.losses += 1
    return stats
