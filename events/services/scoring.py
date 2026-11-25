"""Recording, correcting and disputing scores. Every change is audited."""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from ..models import Match, ScoreAudit
from ..permissions import can_keep_score, can_submit_score
from . import playoffs


class ScoreError(Exception):
    pass


def _state(m):
    if m.status == Match.FORFEIT:
        return f'forfeit→{m.forfeit_winner}'
    if m.status == Match.COMPLETED:
        return f'{m.score_a}-{m.score_b}'
    return m.status


@transaction.atomic
def record_score(match, user, score_a, score_b):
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
        raise ScoreError('A pickleball game cannot end in a tie.')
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
    if can_keep_score(user, match.event):
        match.disputed = False
    match.save()
    ScoreAudit.objects.create(match=match, user=user, action='correction' if correction else 'score',
                              old_value=old, new_value=_state(match))
    playoffs.advance(match)
    return match


@transaction.atomic
def record_forfeit(match, user, winner_side, note=''):
    if not can_keep_score(user, match.event):
        raise PermissionDenied('Only staff can record a forfeit.')
    if winner_side not in ('A', 'B'):
        raise ScoreError('Choose which side wins by forfeit.')
    try:
        playoffs.check_correction_allowed(match, winner_side)
    except playoffs.PlayoffError as exc:
        raise ScoreError(str(exc))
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
    return match


@transaction.atomic
def clear_result(match, user):
    if not can_keep_score(user, match.event):
        raise PermissionDenied('Only staff can clear a result.')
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
    if not (match.has_user(user) or can_keep_score(user, match.event)):
        raise PermissionDenied('Only players in this match or staff can dispute it.')
    match.disputed = True
    match.dispute_note = (note or '')[:240]
    match.save(update_fields=['disputed', 'dispute_note'])
    ScoreAudit.objects.create(match=match, user=user, action='dispute', note=match.dispute_note)
