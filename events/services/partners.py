"""Doubles partners accept or decline before they are on a team.

While an invitation is pending the team keeps its spot, but the invited
player's name is not shown publicly and the match is not on their schedule.
"""
from django.db import transaction
from django.utils import timezone

from ..models import Entry, Event
from . import overlaps, roster
from .lineups import refresh_entry_lineups
from .registration import RegistrationError, find_entry_for, release_invites, resolve_partner


class PartnerError(Exception):
    pass


def invites_for(user):
    if not user.is_authenticated:
        return Entry.objects.none()
    return (Entry.objects.filter(player2=user, status=Entry.ACTIVE, partner_status=Entry.PENDING)
            .exclude(division__event__status=Event.STATUS_COMPLETED)
            .select_related('division__event', 'player1__player'))


@transaction.atomic
def respond(user, entry_id, accept, confirmed=False):
    """Accept or decline. When the division states who may enter, the partner confirms it
    for themselves on accepting; that time is kept apart from the player who registered."""
    entry = (Entry.objects.select_for_update().select_related('division__event')
             .filter(pk=entry_id, player2=user, status=Entry.ACTIVE, partner_status=Entry.PENDING).first())
    if entry is None:
        raise PartnerError('This partner request is no longer open.')
    if accept:
        if find_entry_for(user, entry.division):
            raise PartnerError('You are already registered in this division.')
        if entry.division.eligibility_note and not confirmed:
            raise PartnerError(f'Please confirm you meet the entry rules for {entry.division.name}: '
                               f'{entry.division.eligibility_note}')
        if any(c['hard'] for c in overlaps.member_clashes(roster.future_matches(entry), user)):
            raise PartnerError('You already play at the same time in this event. Ask the director to move a match first.')
        entry.partner_status = Entry.CONFIRMED
        entry.player2_confirmed_at = timezone.now() if entry.division.eligibility_note else None
    else:
        entry.player2 = None
        entry.partner_status = Entry.NEEDED
        entry.player2_confirmed_at = None
    entry.save(update_fields=['player2', 'partner_status', 'player2_confirmed_at'])
    if accept:
        release_invites(user, entry.division)
    refresh_entry_lineups(entry)
    return entry


@transaction.atomic
def change_partner(user, entry_id, text):
    """The player who registered picks another partner after a decline, or while waiting."""
    entry = (Entry.objects.select_for_update().select_related('division__event')
             .filter(pk=entry_id, player1=user, status=Entry.ACTIVE).first())
    if entry is None or entry.division.is_scramble:
        raise PartnerError('That team was not found.')
    if entry.partner_status == Entry.CONFIRMED:
        raise PartnerError('Your partner is confirmed. Ask the director to make a substitution.')
    try:
        partner, name = resolve_partner(text)
    except RegistrationError as exc:
        raise PartnerError(str(exc))
    if not partner and not name:
        raise PartnerError('Enter your partner’s name or email.')
    if partner and partner.pk == user.pk:
        raise PartnerError('You cannot partner with yourself.')
    if partner and find_entry_for(partner, entry.division):
        raise PartnerError('That player is already registered in this division.')
    if any(c['hard'] for c in overlaps.member_clashes(roster.future_matches(entry), partner)):
        raise PartnerError('That player is already playing at the same time in this event.')
    entry.player2, entry.player2_name = partner, name
    entry.partner_status = Entry.PENDING if partner else Entry.CONFIRMED
    entry.player2_confirmed_at = None          # a new partner confirms for themselves
    entry.save(update_fields=['player2', 'player2_name', 'partner_status', 'player2_confirmed_at'])
    refresh_entry_lineups(entry)
    return entry
