"""Slow down password guessing and reset-email floods.

Counts are kept in the database so restarting the server does not clear them.
Emails and addresses are stored only as keyed hashes. Limits follow the email
that was typed, so they behave the same whether or not the account exists.

The address is REMOTE_ADDR. Forwarded headers can be faked, so they are not
read here; on the live site pickleball_site.deploy.ClientAddressMiddleware sets
REMOTE_ADDR from the one entry Render's own proxy wrote.
"""
from datetime import timedelta

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db.models import Q
from django.dispatch import receiver
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Attempt

LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_PER_EMAIL_AND_ADDRESS = 5
LOGIN_PER_EMAIL = 20            # many addresses guessing one account
LOGIN_PER_ADDRESS = 50          # one address guessing many accounts (a club shares one Wi-Fi)
RESET_WINDOW = timedelta(hours=1)
RESET_PER_EMAIL = 3
RESET_PER_ADDRESS = 20
KEEP = timedelta(days=1)
CODE_WINDOW = timedelta(minutes=15)
CODE_PER_ADDRESS = 20           # wrong event join codes from one address


def _hash(value):
    return salted_hmac('users.throttle', (value or '').strip().lower(), algorithm='sha256').hexdigest()


def _address(request):
    return request.META.get('REMOTE_ADDR', '') if request is not None else ''


def _since(kind, window):
    return Attempt.objects.filter(kind=kind, created_at__gt=timezone.now() - window)


def _record(kind, email, request):
    Attempt.objects.filter(created_at__lt=timezone.now() - KEEP).delete()
    Attempt.objects.create(kind=kind, email=_hash(email), address=_hash(_address(request)),
                           created_at=timezone.now())


def login_blocked(request, email):
    if request is None:             # code signing someone in itself, not a visitor guessing
        return False
    recent = _since(Attempt.LOGIN, LOGIN_WINDOW)
    email, address = _hash(email), _hash(_address(request))
    return (recent.filter(email=email, address=address).count() >= LOGIN_PER_EMAIL_AND_ADDRESS
            or recent.filter(email=email).count() >= LOGIN_PER_EMAIL
            or recent.filter(address=address).count() >= LOGIN_PER_ADDRESS)


@receiver(user_login_failed)
def count_failure(sender, credentials, request=None, **kwargs):
    # A refused try is not counted, so waiting always ends the block.
    if request is not None and not getattr(request, 'login_blocked', False):
        _record(Attempt.LOGIN, credentials.get('username') or credentials.get('email'), request)


@receiver(user_logged_in)
def forget_failures(sender, request, user, **kwargs):
    if request is not None:
        Attempt.objects.filter(kind=Attempt.LOGIN, email=_hash(user.email), address=_hash(_address(request))).delete()


def allow_reset(request, email):
    """Count a reset request; False when there were too many (nothing is sent then)."""
    recent = _since(Attempt.RESET, RESET_WINDOW)
    email_hash, address = _hash(email), _hash(_address(request))
    if (recent.filter(email=email_hash).count() >= RESET_PER_EMAIL
            or recent.filter(address=address).count() >= RESET_PER_ADDRESS):
        return False
    _record(Attempt.RESET, email, request)
    return True


def forget_account(user):
    """After a successful reset the owner can log in at once."""
    Attempt.objects.filter(Q(email=_hash(user.email)), kind=Attempt.LOGIN).delete()


def code_blocked(request):
    """Too many wrong join codes from this address lately (codes are guessable only by trying)."""
    return _since(Attempt.CODE, CODE_WINDOW).filter(address=_hash(_address(request))).count() >= CODE_PER_ADDRESS


def count_bad_code(request):
    _record(Attempt.CODE, '', request)
