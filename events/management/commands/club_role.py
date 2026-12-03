"""Give someone a club role, or take it away.

    python manage.py club_role waco-regional someone@example.com director
    python manage.py club_role waco-regional someone@example.com organizer
    python manage.py club_role waco-regional someone@example.com remove

A club director manages every event the club hosts. An organizer creates events
for the club and manages only their own and those they are given a role in.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from events.models import Club, ClubRole


class Command(BaseCommand):
    help = 'Give or remove a club role (director or organizer).'

    def add_arguments(self, parser):
        parser.add_argument('club', help='Club slug, e.g. waco-regional')
        parser.add_argument('email')
        parser.add_argument('role', choices=[ClubRole.DIRECTOR, ClubRole.ORGANIZER, 'remove'])

    def handle(self, club, email, role, **opts):
        club_obj = Club.objects.filter(slug=club).first()
        if club_obj is None:
            raise CommandError(f'No club uses the slug "{club}". See: manage.py club_report')
        user = get_user_model().objects.filter(email__iexact=email.strip()).first()
        if user is None:
            raise CommandError('No account uses that email. They need to sign up first.')
        if role == 'remove':
            gone = ClubRole.objects.filter(club=club_obj, user=user).delete()[0]
            self.stdout.write(f'Removed their role at {club_obj}.' if gone else f'They had no role at {club_obj}.')
            return
        ClubRole.objects.update_or_create(club=club_obj, user=user, defaults={'role': role})
        self.stdout.write(self.style.SUCCESS(f'{email} is now {dict(ClubRole.ROLE_CHOICES)[role].lower()} of {club_obj}.'))
