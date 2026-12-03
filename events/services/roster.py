"""Withdrawals and substitutions, always previewed before they are applied.

Completed and forfeited matches are never edited: their lineup snapshot keeps
the players who actually earned the result.
"""
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import Entry, Match, ScoreAudit
from ..permissions import match_is_public
from . import overlaps, scoring
from .lineups import snapshot_lineup
from .registration import RegistrationError, find_entry_for, release_invites, resolve_partner


class RosterError(Exception):
    pass


def _entry_q(entry):
    return Q(a1=entry) | Q(a2=entry) | Q(b1=entry) | Q(b2=entry)


def entry_matches(entry):
    return (Match.objects.filter(_entry_q(entry)).with_names()
           .order_by('meeting__number', 'slot_index', 'court'))


def future_matches(entry):
    return [m for m in entry_matches(entry) if m.status == Match.SCHEDULED]


def completed_matches(entry):
    return [m for m in entry_matches(entry) if m.is_done]


def side_of(match, entry):
    return 'A' if entry.pk in match.side_entry_ids('A') else 'B'


def _outcome(match, entry):
    """What a withdrawal does to one unplayed match: forfeit, remove or wait."""
    opponents = match.side_entries('B' if side_of(match, entry) == 'A' else 'A')
    if not match_is_public(match):
        return 'remove'      # never announced: drop it from the draft, nobody wins
    if not opponents:
        return 'wait'        # playoff opponent not known yet: they win by default once they are
    if not any(e.is_active for e in opponents):
        return 'remove'      # both sides have withdrawn
    return 'forfeit'


def withdraw_preview(entry):
    groups = {'forfeit': [], 'remove': [], 'wait': []}
    for m in future_matches(entry):
        groups[_outcome(m, entry)].append(m)
    return {'completed': completed_matches(entry), **groups}


@transaction.atomic
def withdraw(entry, user):
    """Withdraw an entry: it loses its remaining matches and opponents win by default.

    Played results are untouched. Returns how many matches had each outcome.
    """
    entry = Entry.objects.select_for_update().get(pk=entry.pk)
    if not entry.is_active:
        raise RosterError('This entry has already withdrawn.')
    entry.status = Entry.WITHDRAWN
    entry.withdrawn_at = timezone.now()
    entry.save(update_fields=['status', 'withdrawn_at'])
    applied = {'forfeit': 0, 'remove': 0, 'wait': 0}
    note = f'{entry.name} withdrew'
    for m in future_matches(entry):
        outcome = _outcome(m, entry)
        if outcome == 'forfeit':
            scoring.record_forfeit(m, user, 'B' if side_of(m, entry) == 'A' else 'A', note=note)
        elif outcome == 'remove':
            m.status = Match.CANCELLED
            m.save(update_fields=['status'])
            ScoreAudit.objects.create(match=m, user=user, action='cancelled', note=note)
        applied[outcome] += 1
    return applied


def _resolve_sub(text, division, allow_name):
    try:
        user, name = resolve_partner(text)
    except RegistrationError as exc:
        raise RosterError(str(exc))
    if not user and not name:
        raise RosterError('Enter the substitute’s email or name.')
    if not user and not allow_name:
        raise RosterError('This substitute needs a player account: enter the email they signed up with.')
    if user and find_entry_for(user, division):
        raise RosterError(f'{text} is already active in this division.')
    return user, name


def substitute_preview(entry, slot, text):
    """Validate and describe a substitution without saving anything."""
    division = entry.division
    if division.is_scramble:
        slot = 'player1'
    if slot not in ('player1', 'player2'):
        raise RosterError('Choose which player is being replaced.')
    user, name = _resolve_sub(text, division, allow_name=(slot == 'player2' and not division.is_scramble))
    from users.models import display_name_for
    new_name = display_name_for(user) if user else name
    if slot == 'player1':
        old_name = display_name_for(entry.player1)
    else:
        old_name = entry.partner_display or 'TBD'
    return {'slot': slot, 'user': user, 'name': name, 'new_name': new_name, 'old_name': old_name,
            'future': future_matches(entry), 'completed': completed_matches(entry),
            'clashes': overlaps.member_clashes(future_matches(entry), user)}


@transaction.atomic
def substitute(entry, slot, text, user):
    preview = substitute_preview(entry, slot, text)
    division = entry.division
    future = preview['future']
    blocked = [c['text'] for c in preview['clashes'] if c['hard']]
    if blocked:
        raise RosterError('Double booking: ' + '; '.join(blocked))
    if preview['user']:
        release_invites(preview['user'], division)
        entry.refresh_from_db()
    if division.is_scramble:
        # A new individual entry takes over the spot and the remaining matches;
        # the original player keeps their completed results and standings row.
        entry.status = Entry.WITHDRAWN
        entry.withdrawn_at = timezone.now()
        entry.save(update_fields=['status', 'withdrawn_at'])
        new = Entry.objects.create(division=division, player1=preview['user'], spot=entry.spot, replaces=entry)
        for m in future:
            for f in ('a1', 'a2', 'b1', 'b2'):
                if getattr(m, f + '_id') == entry.pk:
                    setattr(m, f, new)
            m.save()
            snapshot_lineup(m)
        for plan in entry.absent_from.all():
            plan.absent.remove(entry)
        return new
    if preview['slot'] == 'player1':
        entry.player1 = preview['user']
        entry.player1_confirmed_at = None          # staff made the change; the new player has not confirmed
    else:
        entry.player2 = preview['user']
        entry.player2_name = '' if preview['user'] else preview['name']
        entry.partner_status = Entry.CONFIRMED
        entry.player2_confirmed_at = None
    entry.save()
    for m in future_matches(entry):   # re-read so lineups use the updated entry
        snapshot_lineup(m)
    return entry
