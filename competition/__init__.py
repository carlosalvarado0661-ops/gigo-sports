"""Framework-independent competition logic.

Nothing in this package imports Django. Views, a future mobile API or a
command-line tool can all call these functions with plain Python values:

- targets:   relationship between matches per participant and total matches,
             plus court/time capacity checks.
- pairing:   choosing who plays whom for a meeting.
- scheduler: placing matches on courts and time slots without overlaps.
- rotation:  scramble (rotating partner) rounds.
- standings: win/loss and points tables with tie-breaks.
- playoffs:  seeding and single-elimination brackets.
"""
