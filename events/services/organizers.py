"""Who may create events: people ask, a site admin decides. No Django Admin needed.

Approval makes the person an organizer of the pilot club (Waco Regional). Club
directors are appointed with ``manage.py club_role``; this page never changes them.

Paid subscriptions are not part of the pilot. If they arrive, ``grant`` and
``remove`` are the two places they would call.
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from users.models import OrganizerRequest, Player, display_name_for, player_for

from ..models import Alert, Club, ClubRole

log = logging.getLogger(__name__)


class OrganizerError(Exception):
    pass


def request_for(user):
    return OrganizerRequest.objects.filter(user=user).first()


def pending():
    return (OrganizerRequest.objects.filter(status=OrganizerRequest.PENDING)
            .select_related('user__player').order_by('created_at'))


def current():
    return Player.objects.filter(is_organizer=True).select_related('user').order_by('display_name')


def admin_emails():
    if settings.ORGANIZER_REQUEST_EMAILS:
        return list(settings.ORGANIZER_REQUEST_EMAILS)
    User = get_user_model()
    return sorted(set(User.objects.filter(is_superuser=True, is_active=True).exclude(email='').values_list('email', flat=True)))


def _email_admins(req, review_url):
    to = admin_emails()
    if not to:
        return
    lines = [f'{display_name_for(req.user)} ({req.user.email}) would like to organize events.', '',
             f'Club or group: {req.organization}', f'Courts: {req.location}']
    if req.note:
        lines += ['', req.note]
    lines += ['', f'Approve or decline: {review_url}' if review_url else 'Approve or decline under Organize > Organizers.']

    def send():
        try:
            send_mail(f'Organizer request: {req.organization}', '\n'.join(lines), None, to)
        except Exception:      # the request is saved either way; the Organizers page still shows it
            log.exception('Could not email the organizer request')
    transaction.on_commit(send)


def _tell(user, text):
    Alert.objects.create(user=user, event=None, kind='organizer', text=text)


@transaction.atomic
def ask(user, details, review_url=''):
    """Send a request, or correct the one that is waiting. Admins are emailed when it starts waiting."""
    was_waiting = OrganizerRequest.objects.filter(user=user, status=OrganizerRequest.PENDING).exists()
    req, _ = OrganizerRequest.objects.update_or_create(user=user, defaults={
        **details, 'status': OrganizerRequest.PENDING, 'created_at': timezone.now(),
        'decided_at': None, 'decided_by': None})
    if not was_waiting:
        _email_admins(req, review_url)
    return req


def grant(user):
    player = player_for(user)
    player.is_organizer = True
    player.save(update_fields=['is_organizer'])
    ClubRole.objects.get_or_create(club=Club.default(), user=user, defaults={'role': ClubRole.ORGANIZER})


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
        _tell(req.user, 'Your organizer request was approved. You can now create events under Organize.')
    else:
        _tell(req.user, 'Your organizer request was not approved. You can add details and ask again.')
    return req


@transaction.atomic
def add_by_email(admin, email):
    email = email.strip()
    user = get_user_model().objects.filter(email__iexact=email).first() if email else None
    if user is None:
        raise OrganizerError('No account uses that email. They need to sign up first.')
    if not player_for(user).is_organizer:
        _tell(user, 'You can now create events under Organize.')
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
    ClubRole.objects.filter(user_id=user_id, role=ClubRole.ORGANIZER).delete()
    _tell(player.user, 'You can no longer create new events. The events you already run stay yours.')
    return player
