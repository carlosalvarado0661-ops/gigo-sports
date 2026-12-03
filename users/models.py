import uuid

from django.conf import settings
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from .countries import COUNTRIES, NAMES, flag_emoji


def photo_path(instance, filename):
    """Random name: uploads never keep the player's original file name."""
    return f'profile-photos/{uuid.uuid4().hex}.jpg'


class Player(models.Model):
    """Profile details a player enters once so joining later takes two taps."""
    LEVEL_CHOICES = [('', 'Not set'), ('beginner', 'Beginner'), ('intermediate', 'Intermediate'), ('advanced', 'Advanced')]
    GENDER_CHOICES = [('', 'Prefer not to say'), ('w', 'Woman'), ('m', 'Man'), ('x', 'Non-binary / other')]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='player')
    # The public name on schedules and standings. Kept equal to first + last name by the profile form.
    display_name = models.CharField(max_length=80)
    photo = models.ImageField(upload_to=photo_path, blank=True)
    country = models.CharField(max_length=2, choices=COUNTRIES, blank=True)
    skill_level = models.CharField(max_length=20, choices=LEVEL_CHOICES, blank=True, default='')
    about = models.TextField(max_length=300, blank=True)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_organizer = models.BooleanField(
        default=False, help_text='Can create and direct events from the organizer dashboard.')

    def __str__(self):
        return self.display_name

    @property
    def initials(self):
        words = [w for w in self.display_name.split() if w[0].isalnum()]
        return ''.join(w[0] for w in (words[:1] + words[-1:] if len(words) > 1 else words)).upper() or '?'

    @property
    def flag(self):
        return flag_emoji(self.country)

    @property
    def country_name(self):
        return NAMES.get(self.country, '')

    @property
    def photo_version(self):
        """Changes with every new photo, so browsers never show the old one."""
        return self.photo.name.rsplit('/', 1)[-1][:12] if self.photo else ''


class OrganizerRequest(models.Model):
    """A player asking to create events. One per person; a new request replaces the old one."""
    PENDING, APPROVED, DECLINED = 'pending', 'approved', 'declined'
    STATUS_CHOICES = [(PENDING, 'Waiting for approval'), (APPROVED, 'Approved'), (DECLINED, 'Declined')]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='organizer_request')
    organization = models.CharField('club or group name', max_length=120)
    location = models.CharField('where your courts are', max_length=120)
    note = models.TextField('anything we should know', max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')

    def __str__(self):
        return f'{self.organization} ({self.get_status_display()})'


class Attempt(models.Model):
    """A failed login, a reset request or a wrong join code. Email and address are keyed hashes (see throttle.py)."""
    LOGIN, RESET, CODE = 'login', 'reset', 'code'

    kind = models.CharField(max_length=5)
    email = models.CharField(max_length=64)
    address = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)


def delete_photo_file(storage, name):
    """Remove a stored photo once the database change that dropped it is final."""
    if name:
        transaction.on_commit(lambda: storage.delete(name), robust=True)


@receiver(post_delete, sender=Player)
def delete_photo_with_player(sender, instance, **kwargs):
    if instance.photo:
        delete_photo_file(instance.photo.storage, instance.photo.name)


def fallback_name(user) -> str:
    """Public-safe name for an account with no profile: never its email."""
    return user.get_full_name() or f'Player {user.pk}'


def display_name_for(user) -> str:
    if user is None:
        return ''
    try:
        return user.player.display_name
    except Player.DoesNotExist:
        return fallback_name(user)


def player_for(user) -> Player:
    """The user's profile, created on first use for older accounts."""
    return Player.objects.get_or_create(user=user, defaults={'display_name': fallback_name(user)})[0]
