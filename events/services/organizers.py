"""Who may create events: people ask, a site admin decides. No Django Admin needed.

Paid subscriptions are not part of the pilot. If they arrive, ``grant`` and
``remove`` are the two places they would call.
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from users.models import OrganizerRequest, Player, player_for


class OrganizerError(Exception):
    pass


def request_for(user):
    return OrganizerRequest.objects.filter(user=user).first()


def pending():
    return (OrganizerRequest.objects.filter(status=OrganizerRequest.PENDING)
            .select_related('user__player').order_by('created_at'))


def current():
    return Player.objects.filter(is_organizer=True).select_related('user').order_by('display_name')


@transaction.atomic
def ask(user, details):
    """Send a request, or correct the one that is waiting."""
    OrganizerRequest.objects.update_or_create(user=user, defaults={
        **details, 'status': OrganizerRequest.PENDING, 'created_at': timezone.now(),
        'decided_at': None, 'decided_by': None})


def grant(user):
    player = player_for(user)
    player.is_organizer = True
    player.save(update_fields=['is_organizer'])


@transaction.atomic
def decide(admin, request_id, approve):
    req = (OrganizerRequest.objects.select_for_update()
           .filter(pk=request_id, status=OrganizerRequest.PENDING).first())
    if req is None:
        raise OrganizerError('This request was already answered.')
    req.status = OrganizerRequest.APPROVED if approve else OrganizerRequest.DECLINED
    req.decided_at, req.decided_by = timezone.now(), admin
    req.save()
    if approve:
        grant(req.user)
    return req


@transaction.atomic
def add_by_email(admin, email):
    email = email.strip()
    user = get_user_model().objects.filter(email__iexact=email).first() if email else None
    if user is None:
        raise OrganizerError('No account uses that email. They need to sign up first.')
    grant(user)
    OrganizerRequest.objects.filter(user=user, status=OrganizerRequest.PENDING).update(
        status=OrganizerRequest.APPROVED, decided_at=timezone.now(), decided_by=admin)
    return user


def remove(user_id):
    """Stop someone creating events. They keep the events they already direct."""
    player = Player.objects.filter(user_id=user_id, is_organizer=True).first()
    if player is None:
        raise OrganizerError('That person is not an organizer.')
    player.is_organizer = False
    player.save(update_fields=['is_organizer'])
    return player
