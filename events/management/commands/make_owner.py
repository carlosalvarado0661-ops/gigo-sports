"""Make the site owner's account a site admin and director of the pilot club.

Runs on every deploy (build.sh) and does nothing unless GIGO_OWNER_EMAIL is set.
For a host without a shell (Render's free plan):

1. Sign up on the live site with your own password.
2. In Render, add the environment variable GIGO_OWNER_EMAIL = that email.
3. Deploy again. That account becomes a site admin and director of Waco Regional.

No password is ever put in a setting. It never creates an account and never stops
a deploy: if nobody uses the email yet, it says so and waits for the next deploy.
"""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from events.models import Club, ClubRole


class Command(BaseCommand):
    help = 'Promote the account named by GIGO_OWNER_EMAIL to site admin and pilot-club director.'

    def handle(self, *args, **opts):
        email = os.environ.get('GIGO_OWNER_EMAIL', '').strip()
        if not email:
            self.stdout.write('make_owner: GIGO_OWNER_EMAIL is not set; nothing to do.')
            return
        user = get_user_model().objects.filter(email__iexact=email).first()
        if user is None:
            self.stdout.write('make_owner: no account uses GIGO_OWNER_EMAIL yet. Sign up on the site, then deploy again.')
            return
        if not (user.is_staff and user.is_superuser and user.is_active):
            user.is_staff = user.is_superuser = user.is_active = True
            user.save(update_fields=['is_staff', 'is_superuser', 'is_active'])
        club = Club.default()
        ClubRole.objects.update_or_create(club=club, user=user, defaults={'role': ClubRole.DIRECTOR})
        self.stdout.write(self.style.SUCCESS(f'make_owner: the owner account is a site admin and director of {club.name}.'))
