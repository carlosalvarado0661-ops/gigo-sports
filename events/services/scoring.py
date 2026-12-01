"""Recording, correcting and disputing scores. Every change is audited."""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from ..models import Match, ScoreAudit
from ..permissions import can_staff_score, can_submit_score
from . import playoffs


class ScoreError(Exception):
    pass


def _state(m):
    if m.status == Match.FORFEIT:
        return f'forfeit→{m.forfeit_winner}'
    if m.status == Match.COMPLETED:
        return f'{m.score_a}-{m.score_b}'
    return m.status


def _refuse_cancelled(match):
    if match.status == Match.CANCELLED:
        raise ScoreError('This match was cancelled. Restore it first.')


@transaction.atomic
def record_score(match, user, score_a, score_b):
    if can_staff_score(user, match):
        _refuse_cancelled(match)
    allowed, reason = can_submit_score(user, match)
    if not allowed:
        raise PermissionDenied(reason)
    try:
        a, b = int(score_a), int(score_b)
    except (TypeError, ValueError):
        raise ScoreError('Enter both scores as whole numbers.')
    if a < 0 or b < 0 or a > 99 or b > 99:
        raise ScoreError('Scores must be between 0 and 99.')
    if a == b:
        raise ScoreError('A game cannot end in a tie.')
    if not match.side_entries('A') or not match.side_entries('B'):
        raise ScoreError('Both sides must be decided before a score is entered.')
    new_winner = 'A' if a > b else 'B'
    try:
        playoffs.check_correction_allowed(match, new_winner)
    except playoffs.PlayoffError as exc:
        raise ScoreError(str(exc))
    old = _state(match)
    correction = match.is_done
    match.score_a, match.score_b = a, b
    match.status = Match.COMPLETED
    match.forfeit_winner = ''
    match.score_entered_by = user
    match.score_entered_at = timezone.now()
    if can_staff_score(user, match):
        match.disputed = False
    match.save()
    ScoreAudit.objects.create(match=match, user=user, action='correction' if correction else 'score',
                              old_value=old, new_value=_state(match))
    playoffs.advance(match)
    _default_next_opponent(match, user)
    return match


@transaction.atomic
def record_forfeit(match, user, winner_side, note=''):
    if not can_staff_score(user, match):
        raise PermissionDenied('Only staff can record a forfeit.')
    _refuse_cancelled(match)
    if winner_side not in ('A', 'B'):
        raise ScoreError('Choose which side wins by forfeit.')
    try:
        playoffs.check_correction_allowed(match, winner_side)
    except playoffs.PlayoffError as exc:
        raise ScoreError(str(exc))
    return _apply_forfeit(match, user, winner_side, note)


def _apply_forfeit(match, user, winner_side, note=''):
    old = _state(match)
    match.status = Match.FORFEIT
    match.forfeit_winner = winner_side
    match.score_a = match.score_b = None
    match.score_entered_by = user
    match.score_entered_at = timezone.now()
    match.save()
    ScoreAudit.objects.create(match=match, user=user, action='forfeit', old_value=old,
                              new_value=_state(match), note=note[:240])
    playoffs.advance(match)
    _default_next_opponent(match, user)
    return match


def _default_next_opponent(match, user):
    """A playoff winner whose next opponent already withdrew wins that match by default."""
    nxt, _ = playoffs.next_match(match)
    if nxt is None or nxt.status != Match.SCHEDULED:
        return
    a, b = nxt.side_entries('A'), nxt.side_entries('B')
    if not a or not b:
        return
    a_in, b_in = any(e.is_active for e in a), any(e.is_active for e in b)
    if a_in != b_in:
        out = (b if a_in else a)[0]
        _apply_forfeit(nxt, user, 'A' if a_in else 'B', note=f'{out.name} withdrew')


@transaction.atomic
def clear_result(match, user):
    if not can_staff_score(user, match):
        raise PermissionDenied('Only staff can clear a result.')
    _refuse_cancelled(match)
    nxt, _ = playoffs.next_match(match)
    if nxt and nxt.is_done:
        raise ScoreError('The next playoff round has been played; clear that result first.')
    old = _state(match)
    match.status = Match.SCHEDULED
    match.score_a = match.score_b = None
    match.forfeit_winner = ''
    match.save()
    ScoreAudit.objects.create(match=match, user=user, action='cleared', old_value=old, new_value='scheduled')
    if match.stage == Match.PLAYOFF:
        if nxt:
            field = 'a1' if match.bracket_position % 2 == 0 else 'b1'
            setattr(nxt, field, None)
            nxt.save(update_fields=[field])
            from .lineups import snapshot_lineup
            snapshot_lineup(nxt)
        else:
            match.division.champion = None
            match.division.finished = False
            match.division.save(update_fields=['champion', 'finished'])
    return match


def flag_dispute(match, user, note):
    if not (match.has_user(user) or can_staff_score(user, match)):
        raise PermissionDenied('Only players in this match or staff can dispute it.')
    match.disputed = True
    match.dispute_note = (note or '')[:240]
    match.save(update_fields=['disputed', 'dispute_note'])
    ScoreAudit.objects.create(match=match, user=user, action='dispute', note=match.dispute_note)
