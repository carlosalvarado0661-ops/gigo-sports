# Provisional competition rules (pilot)

These are the rules the pilot software applies today. They are **provisional**:
the client has not confirmed them, and each one is marked where it lives in the
code so it can be changed in one place.

## Standings & tiebreaker rules (whole event)

The organizer sets these in the event form. A **primary method** ranks everyone:

| Primary method | Order |
|---|---|
| **Win-loss record** (default) | win percentage, so uneven numbers of matches compare fairly |
| **Most wins** | most wins, then fewest losses |
| **Total points scored** | most points scored |

**Tiebreakers** then apply, in the organizer's order, only to those still level. Default:
1. point differential (points scored minus points conceded) → 2. head-to-head → 3. total points
scored. *Fewest points conceded* (and *win-loss record*, when points is the primary method) can
also be used. None can be used twice, and none can repeat the primary method.

* When a tiebreaker separates some of a group, the rest start again from the first one.
* Head-to-head is the win percentage in matches **between the tied teams**, and counts only
  when all of them have played each other. A circle (A beat B, B beat C, C beat A) separates
  nobody and the next tiebreaker is used.
* Head-to-head is skipped for scrambles because partners change every match.
* Only finished matches count. Forfeits use the event's forfeit points; byes, cancelled and
  unplayed matches do not count.
* The rules are shown to participants on the event page, when registering, and below the standings.
* They lock at the first result, for everyone, including in Django Admin.
* Events that already had results when this was added (December 2026) keep their earlier rules:
  head-to-head wins first, even if not all tied teams had met, then point differential, then
  points scored.
* Anything still tied after the last tie-break is shown as **unresolved** (`T`).
  If that tie decides who qualifies for a playoff (or who wins a division that
  finishes on the leaderboard), the director **must** order the tied entries on
  the division's *Standings & playoffs* page before seeds can be published.
  That order is recorded as a "director decision". It stops counting as soon as a
  tied team's results change, and the director is asked again. Weekly tables do not use it.
* Code: `competition/standings.py`.

## Weekly vs season standings

* **Weekly** = matches in that week (meeting) only. **Season** = every
  round-robin/league match in the event. Playoff matches are not in either table.
* Standings are recomputed from the current scores every time, so correcting a
  score replaces the old result; it is never counted twice.

## Cancelled and moved matches

* A cancelled match has no winner and counts nowhere. Playoff matches cannot be
  cancelled; record a forfeit instead.
* A match can move to another date of the event or to a new make-up date. A match
  players can already see only moves to a date they can see.

## Scores

* A match is one game with a winner; tied scores are rejected. Scores 0–99.
  (Game-to-11/win-by-2 is not enforced, so rally variants and timed games work.)
* Directors and co-admins can enter and correct any score. That event's scorekeepers can do so for published weeks.
* Only the director (or a site admin) can add or remove co-admins and scorekeepers.
* Players can submit a score **only** for their own match, **only** when the
  director has enabled player scoring, only after the week is published, and only
  once. A recorded score must be corrected by staff.
* Every entry, correction, forfeit, clearing and dispute is written to the
  match's audit history (who, when, old → new).

## Profile statistics

* A player's profile counts every recorded result in any league, tournament or
  playoff, once for each person in that match's lineup: both members of a fixed
  team, and all four scramble players.
* **Forfeits count like the standings:** a win for the side that was there, a loss
  for the side that forfeited. In a scramble, the partner left behind by a
  withdrawal gets neither.
* Byes, cancelled and unplayed matches, and partners who never accepted, do not count.
* Win % = wins ÷ matches played, rounded to a whole number; a dash until there is a result.
* Corrected or cleared scores change the profile at once.

## Score disputes

* Any player in the match (or staff) can flag a recorded score as disputed with a note.
* **The recorded score keeps counting** until staff correct it or confirm it.
  Disputes appear on the organizer dashboard and the event overview.
* When staff save a score, the dispute flag is cleared.

## Forfeits, byes, cancellations and rescheduling

| Outcome | How it counts |
|---|---|
| **Forfeit** | W for the winner, L for the forfeiting side; counts as a match played. The winner is credited the event's *forfeit points* (default 11–0) in points scored/conceded. |
| **Cancelled** | Not counted for anyone. Shown greyed out in history. |
| **Bye** | Sitting out a time slot or a week. Not a match, not counted in standings. Shown to the player as "You have a bye". |
| **Rescheduled** | Same match moved to a new time/court after publication; marked "Rescheduled" with the original time. Counts normally once played. |

## Withdrawals and substitutions

* Withdrawals and substitutions always show a **preview** of the affected
  matches before anything changes.
* **Withdrawal (decided by the project owner):** played results stay as they are.
  The withdrawn team or player automatically loses every remaining published
  match and the opponents win by default (11–0 unless the event sets another
  forfeit score). The spot is freed.
* *Provisional details:* matches in unpublished draft weeks are removed instead
  of awarded, and the director regenerates the draft. In a scramble, the
  withdrawn player's partner for that match is not charged a loss. A playoff
  opponent who is not known yet wins by default once they are.
  To avoid default losses, make a substitution before withdrawing.
* **Doubles partners:** a partner with an account must accept. The team holds its
  spot and can be scheduled meanwhile; the partner is not named publicly until
  they accept. After a decline, the player who registered picks someone else.
  Teams and substitutes added by staff, and guest partners entered by name, are confirmed at once.
* A withdrawn player keeps view access to a private event so they can see past results.
* **Fixed doubles substitution:** the team keeps its standings row. Completed
  matches keep the players who actually played (lineup snapshot); only future
  matches use the new lineup.
* **Scramble substitution:** the substitute gets a new individual standings row
  and takes over the remaining matches; the original player keeps their own
  completed results.

## Scheduling rules

* No team, player, or court can be booked twice in the same slot. Players entered
  in more than one division are checked across divisions, and across every
  meeting of the event on the same day.
* Clashes with a *different* event are only a warning. The other event is named
  only when the same director runs it.
* Guest partners have no account, so two guests with the same name are a warning.
* The *minimum rest* setting is rounded up to whole slots.
* Matches that do not fit are **never dropped**: they are saved as
  *Unscheduled* and publishing is blocked until they get a court and time.
* "Avoid rematches across the league" prefers opponents not yet faced in earlier
  weeks; if that is impossible, the report says how many repeats were needed.
* When matches cannot divide evenly, the director chooses between the options shown
  (round down / round up / keep uneven). Extra matches go to the teams with
  the fewest matches so far this season.

## Settings that lock after play starts

| Setting | Locks when |
|---|---|
| Event type (league/tournament) | any match has a result |
| Division format (fixed/scramble) | the division has any matches |
| Division capacity | cannot go below the number of registered entries |
| Playoff size | playoff seeds are published |
| Ranking method, tiebreakers and forfeit score | any match has a result |
| Completed matches | cannot be moved, re-paired or deleted (clear the result first) |
| A playoff winner | cannot change after the next round is played (clear that round first) |

Regenerating a week only replaces that week's **unplayed** matches; recorded
results and other weeks are never touched. In a published week the new schedule is
a preview until the director publishes it.

Registration closes by itself after the event's last day: the end date, or the
last meeting if that is later.

## Playoffs

* Single elimination for fixed teams; brackets of 2, 4 or 8.
* Seeds are proposed from the official standings in rank order. The director
  can reorder them before publishing. An unplayed bracket can be removed and seeded
  again; once a playoff match has a result the bracket is fixed.
* Seeding needs finished round-robin matches and a result for every qualifier.
* Brackets must fit inside the meeting's time window, or publishing is refused.
* If a round-robin result changes after seeding, or after a leaderboard winner is
  declared, the app warns the director and changes nothing by itself.
  Bracket order keeps seeds 1 and 2 apart until the final (1v4, 2v3 / 1v8, 4v5, 2v7, 3v6).
* A division can instead **finish on the leaderboard** (rank 1 wins).
