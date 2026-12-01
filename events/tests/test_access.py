"""Draft privacy, email privacy, and what co-admins and scorekeepers may do."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from events.models import Division, Entry, Event, EventRole, Match
from events.services import partners, registration, roster, scheduling, scoring
from users.models import Player, display_name_for
from .factories import add_role, add_teams, make_division, make_event, make_meeting, make_user


class AccessBase(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, status=Event.STATUS_LIVE, player_scoring=True)
        self.div = make_division(self.event, capacity=8)
        self.teams = add_teams(self.div, 4)
        self.published = make_meeting(self.event, 1, matches_per_entry=1)
        self.draft = make_meeting(self.event, 2, matches_per_entry=1)
        for m in (self.published, self.draft):
            scheduling.generate_meeting(m)
        scheduling.publish_meeting(self.published)
        self.coadmin, self.keeper = make_user('co'), make_user('keeper')
        add_role(self.event, self.coadmin, EventRole.COADMIN)
        add_role(self.event, self.keeper, EventRole.SCOREKEEPER)
        self.open_match = self.published.matches.first()
        self.draft_match = self.draft.matches.first()

    def score_url(self, match):
        return reverse('events:match_score', args=[match.pk])

    def as_user(self, user=None):
        c = self.client_class()
        if user:
            c.force_login(user)
        return c


class DraftMatchPrivacyTests(AccessBase):
    def test_draft_match_page_hidden_from_everyone_but_managers(self):
        player = self.draft_match.a1.player1
        for user in (None, make_user('stranger'), player, self.keeper):
            self.assertEqual(self.as_user(user).get(self.score_url(self.draft_match)).status_code, 404, user)
        for user in (self.coadmin, self.director):
            self.assertEqual(self.as_user(user).get(self.score_url(self.draft_match)).status_code, 200)

    def test_published_match_page_still_public(self):
        self.assertEqual(self.as_user().get(self.score_url(self.open_match)).status_code, 200)

    def test_unpublishing_hides_match_pages_again(self):
        c = self.as_user(self.director)
        c.post(reverse('events:org_meeting_publish', args=[self.event.slug, 1]), {'action': 'unpublish'})
        self.assertEqual(self.as_user().get(self.score_url(self.open_match)).status_code, 404)

    def test_draft_match_cannot_be_disputed_by_its_player(self):
        c = self.as_user(self.draft_match.a1.player1)
        resp = c.post(reverse('events:match_dispute', args=[self.draft_match.pk]), {'note': 'x'})
        self.assertEqual(resp.status_code, 404)

    def test_playoff_bracket_matches_stay_visible(self):
        m = Match.objects.create(event=self.event, division=self.div, meeting=self.draft, stage=Match.PLAYOFF,
                                 playoff_round=1, bracket_position=0, a1=self.teams[0], b1=self.teams[1])
        self.assertEqual(self.as_user().get(self.score_url(m)).status_code, 200)


class EmailPrivacyTests(AccessBase):
    def test_unknown_partner_email_is_rejected_not_published(self):
        user = make_user('joiner', 'Joiner')
        c = self.as_user(user)
        resp = c.post(reverse('events:join', args=[self.event.slug]) + f'?d={self.div.pk}',
                      {'division': self.div.pk, 'partner': 'friend@nowhere.test'}, follow=True)
        self.assertContains(resp, 'No player account uses that email')
        self.assertFalse(Entry.objects.filter(player1=user).exists())
        c.post(reverse('events:join', args=[self.event.slug]), {'division': self.div.pk, 'partner': 'Friend Name'})
        self.assertEqual(Entry.objects.get(player1=user).name, 'Joiner & Friend Name')

    def test_known_partner_email_still_links_and_shows_their_name(self):
        user, partner = make_user('joiner', 'Joiner'), make_user('mate', 'Mate')
        entry, _ = registration.register(user, self.div, partner='MATE@test.example')
        self.assertEqual(entry.player2, partner)
        self.assertEqual(partners.respond(partner, entry.pk, True).name, 'Joiner & Mate')

    def test_substitute_with_unknown_email_is_rejected(self):
        with self.assertRaises(roster.RosterError):
            roster.substitute_preview(self.teams[0], 'player2', 'friend@nowhere.test')
        self.assertEqual(roster.substitute_preview(self.teams[0], 'player2', 'Guest Name')['new_name'], 'Guest Name')

    def test_accounts_without_a_profile_never_show_their_email(self):
        u = get_user_model().objects.create_user(username='np@test.example', email='np@test.example', password='x')
        self.assertNotIn('@', display_name_for(u))
        self.as_user(u).get(reverse('users:profile'))      # creates the profile on first visit
        self.assertNotIn('@', Player.objects.get(user=u).display_name)


class StaffChangesTests(AccessBase):
    def url(self):
        return reverse('events:org_staff', args=[self.event.slug])

    def test_coadmin_can_see_but_not_change_staff(self):
        c = self.as_user(self.coadmin)
        page = c.get(self.url())
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'Remove')
        self.assertContains(page, 'Only the director')
        other = make_user('other')
        self.assertEqual(c.post(self.url(), {'email': other.email, 'role': 'coadmin'}).status_code, 403)
        role = EventRole.objects.get(user=self.keeper)
        self.assertEqual(c.post(self.url(), {'remove': role.pk}).status_code, 403)
        self.assertEqual(self.event.roles.count(), 2)

    def test_director_can_add_and_remove_staff(self):
        c = self.as_user(self.director)
        other = make_user('other')
        c.post(self.url(), {'email': other.email, 'role': 'scorekeeper'})
        role = EventRole.objects.get(event=self.event, user=other)
        c.post(self.url(), {'remove': role.pk})
        self.assertFalse(EventRole.objects.filter(pk=role.pk).exists())


class ScorekeeperDraftTests(AccessBase):
    def courts(self, user, number=None):
        url = reverse('events:org_courts', args=[self.event.slug])
        return self.as_user(user).get(url + (f'?meeting={number}' if number else ''))

    def test_court_view_offers_published_weeks_only(self):
        page = self.courts(self.keeper)
        self.assertEqual([m.number for m in page.context['meetings']], [1])
        self.assertEqual(self.courts(self.keeper, 2).context['meeting'], self.published)
        self.assertEqual([m.number for m in self.courts(self.coadmin).context['meetings']], [1, 2])

    def test_scorekeeper_cannot_record_anything_on_a_draft_match(self):
        c = self.as_user(self.keeper)
        for data in ({'score_a': 11, 'score_b': 2}, {'action': 'forfeit', 'winner': 'A'}, {'action': 'clear'}):
            self.assertEqual(c.post(self.score_url(self.draft_match), data).status_code, 404)
        # The service refuses too, so a future API cannot bypass the view.
        for call in (lambda: scoring.record_score(self.draft_match, self.keeper, 11, 2),
                     lambda: scoring.record_forfeit(self.draft_match, self.keeper, 'A'),
                     lambda: scoring.clear_result(self.draft_match, self.keeper)):
            with self.assertRaises(PermissionDenied):
                call()
        self.draft_match.refresh_from_db()
        self.assertEqual(self.draft_match.status, Match.SCHEDULED)

    def test_scorekeeper_still_scores_published_weeks_and_managers_score_drafts(self):
        c = self.as_user(self.keeper)
        for data in ({'score_a': 11, 'score_b': 2}, {'score_a': 8, 'score_b': 11}, {'action': 'clear'},
                     {'action': 'forfeit', 'winner': 'B'}):
            self.assertEqual(c.post(self.score_url(self.open_match), data).status_code, 302)
        scoring.record_score(self.draft_match, self.coadmin, 11, 2)
        self.assertEqual(self.draft_match.status, Match.COMPLETED)
