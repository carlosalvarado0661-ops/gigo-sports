from django.conf import settings
from django.db import models


class Player(models.Model):
    """Profile details a player enters once so joining later takes two taps."""
    LEVEL_CHOICES = [('beginner', 'Beginner'), ('intermediate', 'Intermediate'), ('advanced', 'Advanced')]
    GENDER_CHOICES = [('', 'Prefer not to say'), ('w', 'Woman'), ('m', 'Man'), ('x', 'Non-binary / other')]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='player')
    display_name = models.CharField(max_length=80)
    skill_level = models.CharField(max_length=20, choices=LEVEL_CHOICES, default='intermediate')
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_organizer = models.BooleanField(
        default=False, help_text='Can create and direct events from the organizer dashboard.')

    def __str__(self):
        return self.display_name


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
