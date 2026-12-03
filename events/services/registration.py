"""Joining a division safely.

Protection against duplicates and overbooking is layered:
1. SQLite runs every atomic block as BEGIN IMMEDIATE (see settings), so two
   registrations are serialized and the second sees the first one's row.
2. Every active entry holds a numbered spot from 1..capacity, and a partial
   unique constraint forbids two active entries on the same spot or two
   active entries for the same player — a last line of defence in the DB.
"""
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from ..models import Division, Entry
from .lineups import refresh_entry_lineups


class RegistrationError(Exception):
    pass


class DivisionFull(RegistrationError):
    pass


def find_entry_for(user, division):
    return (Entry.objects.filter(division=division, status=Entry.ACTIVE)
            .filter(Q(player1=user) | Q(player2=user, partner_status=Entry.CONFIRMED)).first())


def release_invites(user, division):
    """Once a player is on a team, their other partner requests in the division are declined."""
    for e in Entry.objects.filter(division=division, player2=user, status=Entry.ACTIVE,
                                  partner_status=Entry.PENDING).select_related('division'):
        e.player2, e.partner_status = None, Entry.NEEDED
        e.save(update_fields=['player2', 'partner_status'])
        refresh_entry_lineups(e)


def resolve_partner(text):
    """Return (user, name) for the partner field: an email of an existing
    player links their account, anything else is stored as a name. An unknown
    email is refused: stored as a name it would appear on public pages."""
    text = (text or '').strip()
    if not text:
        return None, ''
    if '@' in text:
        user = get_user_model().objects.filter(email__iexact=text).first()
        if user:
            return user, ''
        raise RegistrationError('No player account uses that email. Enter their name instead, '
                                'or ask them to sign up first.')
    return None, text[:80]


def clean_team_name(text):
    """Team names are public, so an email address is refused."""
    text = ' '.join((text or '').split())[:80]
    if '@' in text:
        raise RegistrationError('Use a team name, not an email address. Team names are shown publicly.')
    return text


def register(user, division, partner='', team_name='', by_staff=False, confirmed=False):
    """Register ``user`` in ``division``. Returns (entry, created).

    Re-submitting returns the existing entry instead of creating a second one.
    When the division states who may enter, the player must confirm it themselves
    (``confirmed``); the time they did is kept. Staff registrations record none.
    """
    event = division.event
    team_name = clean_team_name(team_name)
    if not by_staff and not event.is_registration_open:
        raise RegistrationError('Registration is closed for this event.')

    try:
        with transaction.atomic():
            division = Division.objects.select_for_update().get(pk=division.pk)
            existing = find_entry_for(user, division)
            if existing:
                return existing, False
            if division.eligibility_note and not by_staff and not confirmed:
                raise RegistrationError(f'Please confirm you meet the entry rules for {division.name}: '
                                        f'{division.eligibility_note}')

            partner_user, partner_name = (None, '')
            if not division.is_scramble:
                partner_user, partner_name = resolve_partner(partner)
                if not partner_user and not partner_name:
                    raise RegistrationError('Fixed doubles needs a partner: enter their name or email.')
                if partner_user and partner_user.pk == user.pk:
                    raise RegistrationError('You cannot partner with yourself.')
                if partner_user and find_entry_for(partner_user, division):
                    raise RegistrationError('That player is already registered in this division.')

            taken = set(division.active_entries().values_list('spot', flat=True))
            free = next((s for s in range(1, division.capacity + 1) if s not in taken), None)
            if free is None:
                raise DivisionFull(f'Sorry — {division.name} is full.')
            entry = Entry.objects.create(division=division, player1=user, player2=partner_user,
                                         player2_name=partner_name, team_name=team_name, spot=free,
                                         partner_status=(Entry.PENDING if partner_user and not by_staff
                                                         else Entry.CONFIRMED),
                                         player1_confirmed_at=(timezone.now() if confirmed and not by_staff
                                                               and division.eligibility_note else None))
            release_invites(user, division)
            if partner_user and by_staff:
                release_invites(partner_user, division)
            return entry, True
    except IntegrityError:
        existing = find_entry_for(user, division)
        if existing:
            return existing, False
        raise DivisionFull(f'Sorry — the last spot in {division.name} was just taken.')
