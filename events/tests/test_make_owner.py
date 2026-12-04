"""make_owner: the site owner becomes admin and pilot-club director without a shell, and never by accident."""
import io
import os
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from events.models import Club, ClubRole
from .factories import make_user


def run(email=None):
    """Run make_owner with GIGO_OWNER_EMAIL set to ``email``, or unset."""
    out = io.StringIO()
    with mock.patch.dict(os.environ):          # restored afterwards
        os.environ.pop('GIGO_OWNER_EMAIL', None)
        if email is not None:
            os.environ['GIGO_OWNER_EMAIL'] = email
        call_command('make_owner', stdout=out)
    return out.getvalue()


class MakeOwnerTests(TestCase):
    def test_does_nothing_without_the_setting(self):
        user = make_user('owner')
        self.assertIn('nothing to do', run())
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertFalse(ClubRole.objects.exists())

    def test_waits_when_nobody_has_signed_up_with_that_email(self):
        self.assertIn('Sign up on the site, then restart or deploy', run('nobody@test.example'))
        self.assertFalse(ClubRole.objects.exists())

    def test_promotes_the_existing_account_once(self):
        user = make_user('owner')
        for _ in range(2):                                     # every deploy runs it; the second changes nothing
            out = run('OWNER@test.example')
        user.refresh_from_db()
        self.assertTrue(user.is_superuser and user.is_staff)
        self.assertEqual(list(ClubRole.objects.values_list('club', 'user', 'role')),
                         [(Club.default().pk, user.pk, ClubRole.DIRECTOR)])
        self.assertNotIn('owner@test.example', out.lower())    # the email is not written to the deploy log

    def test_other_accounts_are_untouched(self):
        owner, other = make_user('owner'), make_user('other')
        run(owner.email)
        other.refresh_from_db()
        self.assertFalse(other.is_superuser)
        self.assertFalse(ClubRole.objects.filter(user=other).exists())

    def test_a_database_error_never_stops_the_site_from_starting(self):
        from django.db import OperationalError
        with mock.patch('events.management.commands.make_owner.Command.promote', side_effect=OperationalError('down')):
            err = io.StringIO()
            with mock.patch.dict(os.environ, {'GIGO_OWNER_EMAIL': 'owner@test.example'}):
                call_command('make_owner', stdout=io.StringIO(), stderr=err)
        self.assertIn('could not be reached', err.getvalue())
