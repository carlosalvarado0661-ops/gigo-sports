"""Signup, My Profile, Edit Profile, photos and real match statistics."""
import io
import os
import re
import tempfile
from html import unescape

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from events.models import Division, Entry, Event, Match, MatchLineup
from events.services import playoffs, registration, roster, scheduling, scoring
from events.services.lineups import snapshot_lineup
from events.services.player_stats import stats_for
from events.tests.factories import PASSWORD, add_players, add_teams, make_division, make_event, make_meeting, make_user
from users.models import Player, player_for

NEW = {'first_name': 'Nina', 'last_name': 'New', 'email': 'nina@test.example',
       'password1': 'a-strong-pass-951', 'password2': 'a-strong-pass-951'}
PROFILE, EDIT, PHOTO = reverse('users:profile'), reverse('users:profile_edit'), reverse('users:photo')


def image(fmt='JPEG', size=(800, 600), color='red', name=None, exif=None):
    buf = io.BytesIO()
    kwargs = {'exif': exif} if exif else {}
    Image.new('RGBA' if fmt == 'PNG' else 'RGB', size, color).save(buf, fmt, **kwargs)
    return SimpleUploadedFile(name or f'me.{fmt.lower()}', buf.getvalue(), content_type=f'image/{fmt.lower()}')


class MediaTestCase(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.media = tmp.name
        self.user = make_user('pat', 'Pat Player')
        self.client.force_login(self.user)

    def files(self):
        return [os.path.join(d, f) for d, _, fs in os.walk(self.media) for f in fs]

    def save(self, client=None, **kw):
        data = {'first_name': 'Pat', 'last_name': 'Player', 'country': '', 'skill_level': '', 'about': '', 'phone': '', 'gender': ''}
        data.update(kw)
        with self.captureOnCommitCallbacks(execute=True):
            return (client or self.client).post(EDIT, data)

    def player(self):
        return Player.objects.get(user=self.user)


class SignupTests(TestCase):
    def test_short_form(self):
        form = self.client.get(reverse('users:register')).context['form']
        self.assertEqual(list(form.fields), ['first_name', 'last_name', 'email', 'password1', 'password2'])

    def test_new_account_has_profile_name_and_no_optional_details(self):
        self.client.post(reverse('users:register'), NEW)
        u = get_user_model().objects.get(email='nina@test.example')
        self.assertEqual((u.first_name, u.last_name, u.player.display_name, u.player.skill_level, u.player.country),
                         ('Nina', 'New', 'Nina New', '', ''))
        self.assertFalse(u.player.is_organizer or u.is_staff)

    def test_signup_from_private_invitation_returns_to_same_selection(self):
        director = make_user('director', organizer=True)
        event = make_event(director, visibility=Event.VIS_PRIVATE)
        make_division(event, level='beginner', fmt=Division.SCRAMBLE)
        chosen = make_division(event, level='advanced', fmt=Division.SCRAMBLE)
        # Follow the real pages: invitation → registration → log in → "Create an account" → sign up.
        page = self.client.get(reverse('events:invite', args=[event.join_code]) + f'?d={chosen.pk}', follow=True)
        link = unescape(re.search(r'href="([^"]*)"[^>]*>Create an account', page.content.decode()).group(1))
        form_page = self.client.get(link)
        nxt = unescape(re.search(r'name="next" value="([^"]*)"', form_page.content.decode()).group(1))
        bad = self.client.post(reverse('users:register'), {**NEW, 'password2': 'different', 'next': nxt})
        self.assertIn(f'?d={chosen.pk}', unescape(bad.content.decode()))      # kept after a mistake
        resp = self.client.post(reverse('users:register'), {**NEW, 'next': nxt}, follow=True)
        self.assertEqual(resp.request['PATH_INFO'], reverse('events:join', args=[event.slug]))
        self.assertEqual(resp.context['preselected'], chosen)
        self.client.post(f"{resp.request['PATH_INFO']}?d={chosen.pk}", {'division': chosen.pk})
        self.assertEqual(Entry.objects.get(player1__email='nina@test.example').division, chosen)

    def test_rejects_other_sites_emails_as_names_and_duplicates(self):
        resp = self.client.post(reverse('users:register'), {**NEW, 'next': '//evil.test/'})
        self.assertRedirects(resp, reverse('events:home'))
        self.client.logout()
        self.assertContains(self.client.post(reverse('users:register'), NEW), 'already exists')
        resp = self.client.post(reverse('users:register'), {**NEW, 'email': 'b@test.example', 'first_name': 'b@test.example'})
        self.assertContains(resp, 'Use a name, not an email')
        self.assertFalse(get_user_model().objects.filter(email='b@test.example').exists())

    def test_signed_in_player_is_sent_on(self):
        self.client.force_login(make_user('in'))
        self.assertRedirects(self.client.get(reverse('users:register') + '?next=/events/'), '/events/')


class ProfileTests(MediaTestCase):
    def test_login_required(self):
        anon = self.client_class()
        for url in (PROFILE, EDIT, PHOTO):
            self.assertRedirects(anon.get(url), f"{reverse('users:login')}?next={url}")

    def test_existing_account_without_a_profile_row_can_open_it(self):
        old = get_user_model().objects.create_user(username='old@test.example', email='old@test.example', password=PASSWORD)
        c = self.client_class()
        c.post(reverse('users:login'), {'username': 'old@test.example', 'password': PASSWORD})
        self.assertEqual(c.get(PROFILE).status_code, 200)
        self.assertEqual(c.get(EDIT).status_code, 200)
        self.assertTrue(Player.objects.filter(user=old).exists())

    def test_overview_shows_initials_and_links(self):
        page = self.client.get(PROFILE)
        self.assertContains(page, 'Pat Player')
        self.assertContains(page, '>PP<')
        self.assertContains(page, 'Edit profile')
        self.assertContains(page, 'btn light block">Log out')
        for text in ('MVP', 'No Shows'):
            self.assertNotContains(page, text)

    def test_profile_is_in_the_navigation(self):
        page = self.client.get('/sports/pickleball/').content.decode()
        self.assertEqual(len(re.findall(rf'href="{PROFILE}"', page)), 2)     # header and phone tab bar

    def test_save_shows_on_profile_and_everywhere_the_name_appears(self):
        event = make_event(make_user('director', organizer=True))
        div = make_division(event, capacity=4)
        registration.register(self.user, div, partner='Guest', by_staff=True)
        add_teams(div, 1)
        w = make_meeting(event, 1, matches_per_entry=1)
        scheduling.generate_meeting(w)
        resp = self.save(first_name='  Patricia ', last_name='Del  Valle', country='GT', skill_level='advanced',
                         about='Lefty.\n<script>x</script>', phone='555 0100')
        self.assertRedirects(resp, PROFILE)
        page = self.client.get(PROFILE)
        for text in ('Patricia Del Valle', 'Advanced', 'Guatemala', '\U0001F1EC\U0001F1F9', 'Lefty.', '&lt;script&gt;'):
            self.assertContains(page, text)
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ('Patricia', 'Del Valle'))
        self.assertTrue(MatchLineup.objects.filter(user=self.user, name='Patricia Del Valle').exists())
        self.assertContains(self.client.get(reverse('events:standings', args=[event.slug])), 'Patricia Del Valle &amp; Guest')

    def test_email_and_phone_are_never_public(self):
        self.save(phone='555 0199', about='Hello')
        event = make_event(make_user('director', organizer=True))
        registration.register(self.user, make_division(event, fmt=Division.SCRAMBLE), by_staff=True)
        for url in ('/sports/pickleball/', event.get_absolute_url(), reverse('events:standings', args=[event.slug])):
            page = self.client_class().get(url)
            self.assertNotContains(page, '555 0199')
            self.assertNotContains(page, 'pat@test.example')

    def test_validation(self):
        for field, value in (('country', 'ZZ'), ('skill_level', 'pro'), ('about', 'x' * 301), ('first_name', ''), ('last_name', 'a@b.co')):
            resp = self.save(**{field: value})
            self.assertTrue(resp.context['form'].errors.get(field), field)
        self.assertEqual(self.player().display_name, 'Pat Player')

    def test_older_accounts_prefill_names_from_the_public_name(self):
        initial = self.client.get(EDIT).context['form']
        self.assertEqual((initial['first_name'].value(), initial['last_name'].value()), ('Pat', 'Player'))

    def test_a_player_cannot_edit_or_see_anyone_else(self):
        other = make_user('other', 'Other Person')
        player_for(other)
        self.save(user=other.pk, id=other.player.pk, pk=other.player.pk, is_organizer='on', first_name='Hacked', new_photo=image())
        other.refresh_from_db()
        self.assertEqual((other.player.display_name, bool(other.player.photo)), ('Other Person', False))
        self.assertFalse(self.player().is_organizer)
        c = self.client_class()
        c.force_login(other)
        self.assertEqual(c.get(PHOTO).status_code, 404)                      # not Pat's photo
        self.assertNotContains(c.get(EDIT), 'Hacked')
        for url in (f'{PROFILE}{self.user.pk}/', f'{PROFILE}{self.user.pk}/edit/'):
            self.assertEqual(c.get(url).status_code, 404)

    def test_csrf_protected(self):
        c = self.client_class(enforce_csrf_checks=True)
        c.force_login(self.user)
        self.assertEqual(c.post(EDIT, {'first_name': 'X', 'last_name': 'Y'}).status_code, 403)


class PhotoTests(MediaTestCase):
    def test_upload_persists_and_is_cleaned(self):
        exif = Image.Exif()
        exif[0x010E] = 'secret note'
        self.save(new_photo=image(exif=exif, name='home address.jpg'))
        self.assertEqual(len(self.files()), 1)
        self.assertNotIn('home', self.files()[0])
        fresh = self.client_class()
        fresh.force_login(self.user)
        for _ in range(2):                                                   # survives a refresh
            page = fresh.get(PROFILE).content.decode()
            src = re.search(r'src="(/users/photo/[^"]*)"', page).group(1)
            resp = fresh.get(src)
            self.assertEqual((resp.status_code, resp['Content-Type']), (200, 'image/jpeg'))
        img = Image.open(io.BytesIO(resp.content))
        self.assertEqual((img.format, img.size, len(img.getexif())), ('JPEG', (512, 512), 0))

    def test_replace_then_remove(self):
        self.save(new_photo=image())
        first = self.player().photo.name
        self.save(new_photo=image('PNG', color='blue'))
        second = self.player().photo.name
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.files()), 1)                               # the old file is gone
        self.save(about='no photo change')
        self.assertEqual(self.player().photo.name, second)
        self.save(remove_photo='on')
        self.assertEqual((bool(self.player().photo), self.files()), (False, []))
        self.assertContains(self.client.get(PROFILE), '>PP<')
        self.assertEqual(self.client.get(PHOTO).status_code, 404)

    def test_choosing_a_new_photo_wins_over_remove(self):
        self.save(new_photo=image(), remove_photo='on')
        self.assertTrue(self.player().photo)

    def test_webp_accepted_and_transparent_png_flattened(self):
        self.save(new_photo=image('WEBP'))
        self.assertTrue(self.player().photo)
        self.save(new_photo=image('PNG', color=(0, 0, 0, 0)))
        self.assertEqual(Image.open(self.player().photo.path).getpixel((5, 5)), (255, 255, 255))

    def test_bad_files_rejected_and_old_photo_kept(self):
        self.save(new_photo=image())
        keep = self.player().photo.name
        gif = io.BytesIO()
        Image.new('RGB', (10, 10)).save(gif, 'GIF')
        truncated = image().read()[:400]
        for name, data, message in (
                ('x.jpg', b'<script>alert(1)</script>', 'JPEG, PNG or WebP'),
                ('x.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'JPEG, PNG or WebP'),
                ('x.jpg', gif.getvalue(), 'JPEG, PNG or WebP'),
                ('x.jpg', truncated, 'JPEG, PNG or WebP'),
                ('x.jpg', b'\xff\xd8\xff' + b'0' * (5 * 1024 * 1024), 'larger than 5 MB')):
            resp = self.save(new_photo=SimpleUploadedFile(name, data, content_type='image/jpeg'))
            self.assertContains(resp, message)
            self.assertEqual(self.player().photo.name, keep)
        resp = self.save(new_photo=image('PNG', size=(9000, 5000)))
        self.assertContains(resp, 'too many pixels')
        self.assertEqual(len(self.files()), 1)

    def test_phone_rotation_is_applied(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        img = Image.new('RGB', (400, 400), 'red')
        img.paste('blue', (0, 0, 400, 200))
        buf = io.BytesIO()
        img.save(buf, 'JPEG', exif=exif)
        self.save(new_photo=SimpleUploadedFile('r.jpg', buf.getvalue(), content_type='image/jpeg'))
        r, g, b = Image.open(self.player().photo.path).getpixel((500, 256))
        self.assertGreater(b, r)          # blue top ends up on the right

    def test_photo_file_removed_with_account(self):
        self.save(new_photo=image())
        with self.captureOnCommitCallbacks(execute=True):
            self.user.delete()
        self.assertEqual(self.files(), [])


class StatsTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.pat = make_user('pat', 'Pat Player')
        self.event = make_event(self.director, status=Event.STATUS_LIVE)
        self.div = make_division(self.event, capacity=8)
        self.entry, _ = registration.register(self.pat, self.div, partner='Guest', by_staff=True)
        self.others = add_teams(self.div, 4)
        self.meeting = make_meeting(self.event, 1)

    def match(self, a, b, division=None, event=None):
        pair = lambda x: x if isinstance(x, (list, tuple)) else [x, None]
        (a1, a2), (b1, b2) = pair(a), pair(b)
        m = Match.objects.create(event=event or self.event, division=division or self.div, meeting=self.meeting,
                                 a1=a1, a2=a2, b1=b1, b2=b2)
        snapshot_lineup(m)
        return m

    def record(self):
        s = stats_for(self.pat)
        return s.played, s.wins, s.losses, s.win_percent_label

    def play(self, won, opponent=0):
        m = self.match(self.entry, self.others[opponent])
        return scoring.record_score(m, self.director, 11 if won else 4, 4 if won else 11)

    def test_new_player_shows_zero_and_a_dash(self):
        self.assertEqual(self.record(), (0, 0, 0, '—'))
        self.client.force_login(self.pat)
        self.assertContains(self.client.get(PROFILE), '<dd>—</dd>', html=True)

    def test_three_wins_one_loss_is_four_played_and_75_percent(self):
        for i, won in enumerate((True, True, True, False)):
            self.play(won, i)
        self.assertEqual(self.record(), (4, 3, 1, '75%'))
        self.client.force_login(self.pat)
        page = self.client.get(PROFILE)
        for value in ('4', '3', '1', '75%'):
            self.assertContains(page, f'<dd>{value}</dd>', html=True)

    def test_corrected_and_cleared_scores(self):
        m = self.play(True)
        scoring.record_score(m, self.director, 5, 11)
        self.assertEqual(self.record(), (1, 0, 1, '0%'))
        scoring.clear_result(m, self.director)
        self.assertEqual(self.record(), (0, 0, 0, '—'))

    def test_unplayed_cancelled_and_byes_do_not_count(self):
        self.match(self.entry, self.others[0])
        cancelled = self.match(self.entry, self.others[1])
        Match.objects.filter(pk=cancelled.pk).update(status=Match.CANCELLED)
        scoring.record_score(self.match(self.others[2], self.others[3]), self.director, 11, 2)   # Pat has a bye
        self.assertEqual(self.record()[0], 0)

    def test_forfeits_follow_standings(self):
        scoring.record_forfeit(self.match(self.entry, self.others[0]), self.director, 'A')
        scoring.record_forfeit(self.match(self.others[1], self.entry), self.director, 'A')
        self.assertEqual(self.record(), (2, 1, 1, '50%'))

    def test_withdrawal_counts_default_losses_and_wins(self):
        self.match(self.entry, self.others[0])
        scheduling.Meeting.objects.filter(pk=self.meeting.pk).update(status='published')
        roster.withdraw(self.entry, self.director)
        self.assertEqual(self.record(), (1, 0, 1, '0%'))
        self.assertEqual(stats_for(self.others[0].player2).wins, 1)          # both members of a team count

    def test_leagues_tournaments_and_scrambles_add_up_once_each(self):
        self.play(True)
        cup = make_event(self.director, name='Cup', kind='tournament', status=Event.STATUS_LIVE)
        scr = make_division(cup, fmt=Division.SCRAMBLE)
        mine, _ = registration.register(self.pat, scr, by_staff=True)
        s = add_players(scr, 5)
        scoring.record_score(self.match([mine, s[0]], [s[1], s[2]], scr, cup), self.director, 11, 7)
        scoring.record_score(self.match([s[0], s[1]], [s[3], mine], scr, cup), self.director, 11, 9)   # new partner
        self.assertEqual(self.record(), (3, 2, 1, '67%'))
        self.assertEqual((stats_for(s[0].player1).wins, stats_for(s[4].player1).played), (2, 0))

    def test_scramble_partner_left_behind_gets_no_loss(self):
        scr = make_division(self.event, fmt=Division.SCRAMBLE, level='beginner')
        mine, _ = registration.register(self.pat, scr, by_staff=True)
        s = add_players(scr, 3)
        self.match([mine, s[0]], [s[1], s[2]], scr)
        scheduling.Meeting.objects.filter(pk=self.meeting.pk).update(status='published')
        roster.withdraw(s[0], self.director)
        self.assertEqual(self.record()[0], 0)
        self.assertEqual((stats_for(s[0].player1).losses, stats_for(s[1].player1).wins), (1, 1))

    def test_substitution_credits_whoever_actually_played(self):
        team = self.others[0]
        old, sub = team.player2, make_user('sub', 'Sub')
        scoring.record_score(self.match(team, self.others[1]), self.director, 11, 3)
        later = self.match(team, self.others[2])
        roster.substitute(team, 'player2', sub.email, self.director)
        scoring.record_score(Match.objects.get(pk=later.pk), self.director, 11, 3)
        self.assertEqual((stats_for(old).played, stats_for(sub).played, stats_for(team.player1).played), (1, 1, 2))

    def test_partner_who_never_accepted_gets_no_record(self):
        avery = make_user('avery', 'Avery')
        e, _ = registration.register(make_user('cap', 'Cap'), self.div, partner=avery.email)
        scoring.record_score(self.match(e, self.others[0]), self.director, 11, 3)
        self.assertEqual(stats_for(avery).played, 0)

    def test_playoff_matches_count(self):
        m = self.match(self.entry, self.others[0])
        Match.objects.filter(pk=m.pk).update(stage=Match.PLAYOFF, playoff_round=1, bracket_position=0)
        Division.objects.filter(pk=self.div.pk).update(playoff_size=2)
        scoring.record_score(Match.objects.get(pk=m.pk), self.director, 11, 8)
        self.assertEqual(self.record(), (1, 1, 0, '100%'))

    def test_renaming_never_changes_who_earned_a_result(self):
        m = self.play(True)
        self.client.force_login(self.pat)
        self.client.post(EDIT, {'first_name': 'Patricia', 'last_name': 'Stone'})
        self.assertEqual(self.record(), (1, 1, 0, '100%'))
        self.assertEqual(MatchLineup.objects.get(match=m, user=self.pat).name, 'Patricia Stone')
