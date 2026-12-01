"""Regenerating after some matches were played, target decisions, and requested pairings."""
import random
from collections import Counter
from datetime import time

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from competition import rotation
from events.models import Division, Match, Meeting, MeetingPlan
from events.services import proposals, review, scheduling, scoring
from .factories import PASSWORD, add_players, add_teams, make_division, make_event, make_meeting, make_user


class Base(TestCase):
    teams_n, fmt = 6, Division.FIXED

    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director)
        self.div = make_division(self.event, fmt=self.fmt, capacity=12)
        self.teams = (add_teams if self.fmt == Division.FIXED else add_players)(self.div, self.teams_n)
        self.client.login(username=self.director.username, password=PASSWORD)

    def play(self, meeting, count, start=0):
        for m in list(meeting.matches.order_by('slot_index', 'court'))[start:start + count]:
            scoring.record_score(m, self.director, 11, 2)

    def fresh(self, meeting):
        return Meeting.objects.get(pk=meeting.pk)

    def per(self, meeting):
        return Counter(e for m in meeting.matches.exclude(status=Match.CANCELLED) for e in m.entry_ids())

    def opponents(self, meeting):
        return Counter(frozenset(m.entry_ids()) for m in meeting.matches.all())

    def partners(self, meeting):
        return Counter(frozenset(m.side_entry_ids(s)) for m in meeting.matches.all() for s in 'AB')

    def form(self, meeting, then='save', **plan):
        p = meeting.plans.get()
        data = {'m-date': meeting.date.isoformat(), 'm-start_time': '18:00', 'm-end_time': '20:00', 'm-courts': '4',
                'm-slot_minutes': '20', 'm-rest_minutes': '0', 'm-label': '', 'then': then}
        values = {'rule': 'count', 'matches_per_entry': '2', 'total_matches': '', 'target_choice': '',
                  'rematch_policy': 'avoid_meeting'} | plan
        return data | {f'p{p.pk}-{k}': v for k, v in values.items()}

    def send(self, meeting, then='save', extra=None, **plan):
        return self.client.post(reverse('events:org_meeting', args=[self.event.slug, meeting.number]),
                                self.form(meeting, then, **plan) | (extra or {}), follow=True)

    def target(self, meeting):
        return scheduling.analyze_meeting(self.fresh(meeting))['divisions'][0]['target']


class AfterPlayTests(Base):
    def test_a_requested_pairing_already_played_is_not_repeated(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        w.plans.get().requested.create(entry_a=self.teams[0], entry_b=self.teams[5])
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        pair = frozenset((self.teams[0].pk, self.teams[5].pk))
        scoring.record_score(next(m for m in w.matches.all() if frozenset(m.entry_ids()) == pair), self.director, 11, 2)
        scheduling.generate_meeting(self.fresh(w))
        self.assertEqual(self.opponents(w)[pair], 1)
        self.assertEqual(set(self.per(w).values()), {2})

    def test_regenerating_around_played_matches_adds_no_avoidable_rematch(self):
        for k in range(8):
            with self.subTest(k=k):
                w = make_meeting(self.event, 10 + k, matches_per_entry=3)
                scheduling.generate_meeting(w)
                scheduling.publish_meeting(w)
                self.play(w, 3, start=k % 5)
                scheduling.generate_meeting(self.fresh(w), seed=k)
                self.assertEqual(max(self.opponents(w).values()), 1)
                self.assertEqual(set(self.per(w).values()), {3})
                self.assertEqual(review.review(self.fresh(w))['warnings'], [])

    def test_uneven_targets_go_to_teams_that_already_played_more(self):
        w = make_meeting(self.event, 1, matches_per_entry=None, total_matches=4, target_choice='accept')
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        last = self.teams[-1]
        Match.objects.filter(meeting=w).delete()
        from .test_reliability import add_match
        for slot, other in enumerate(self.teams[:2]):
            scoring.record_score(add_match(w, self.div, last, other, slot, 1), self.director, 11, 2)
        report = scheduling.generate_meeting(self.fresh(w))
        self.assertEqual(report['divisions'][0]['notes'], [])      # nobody is left short
        self.assertEqual(w.matches.count(), 4)
        self.assertEqual(self.per(w)[last.pk], 2)
        self.assertEqual(sorted(self.per(w).values()), [1, 1, 1, 1, 2, 2])

    def test_preview_of_a_published_week_follows_the_same_rules(self):
        w = make_meeting(self.event, 1, matches_per_entry=3)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.play(w, 4)
        p = proposals.propose(self.fresh(w))
        self.assertEqual((p['blocking'], p['review']['warnings']), ([], []))

    def test_round_robin_plays_only_what_is_left(self):
        w = make_meeting(self.event, 1, rule='rr1', end=time(22))
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.play(w, 6)
        scheduling.generate_meeting(self.fresh(w))
        self.assertEqual((w.matches.count(), max(self.opponents(w).values())), (15, 1))


class ScrambleAfterPlayTests(Base):
    teams_n, fmt = 8, Division.SCRAMBLE

    def test_full_rotation_continues_instead_of_starting_over(self):
        for played in (1, 2, 4, 5):
            with self.subTest(played=played):
                w = make_meeting(self.event, 10 + played, courts=2, end=time(21), rule='rotation', matches_per_entry=None)
                scheduling.generate_meeting(w)
                scheduling.publish_meeting(w)
                self.play(w, played)
                scheduling.generate_meeting(self.fresh(w))
                self.assertEqual(w.matches.count(), 14)
                self.assertEqual(set(self.partners(w).values()), {1})
                self.assertEqual(len(self.partners(w)), 28)
                self.assertEqual(set(self.per(w).values()), {7})

    def test_rotation_after_a_hand_edited_match_never_repeats_partners(self):
        w = make_meeting(self.event, 1, courts=2, end=time(22), rule='rotation', matches_per_entry=None)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        m, other = list(w.matches.filter(slot_index=0).order_by('court'))
        m.b1, m.b2, other.a1, other.a2 = other.a1, other.a2, m.b1, m.b2      # same partners, new opponents
        m.save()
        other.save()
        scoring.record_score(m, self.director, 11, 3)
        report = scheduling.generate_meeting(self.fresh(w))
        self.assertEqual(max(self.partners(w).values()), 1)
        missing = sum('could not be partnered' in n for n in report['divisions'][0]['notes'])
        self.assertEqual(len(self.partners(w)) + missing, 28)

    def test_partial_scramble_stays_even_and_avoids_todays_partners(self):
        for played in (1, 2, 3):
            with self.subTest(played=played):
                w = make_meeting(self.event, 20 + played, courts=2, rule='count', matches_per_entry=3,
                                 rematch_policy='allow')
                scheduling.generate_meeting(w)
                scheduling.publish_meeting(w)
                self.play(w, played)
                scheduling.generate_meeting(self.fresh(w))
                self.assertEqual(set(self.per(w).values()), {3})
                self.assertEqual(max(self.partners(w).values()), 1)

    def test_scramble_pairings_are_refused_clearly(self):
        w = make_meeting(self.event, 1, courts=2, rule='rotation', matches_per_entry=None)
        p = w.plans.get()
        r = self.send(w, f'pair-{p.pk}', {f'rp{p.pk}-entry_a': self.teams[0].pk, f'rp{p.pk}-entry_b': self.teams[1].pk},
                      rule='rotation')
        self.assertContains(r, 'Scrambles rotate partners')
        self.assertFalse(p.requested.exists())


class RemainingRotationTests(SimpleTestCase):
    def test_leftover_partnerships_make_valid_matches_and_nothing_is_lost(self):
        players = list(range(8))
        full = [m for r in rotation.full_partner_rotation(players) for m in r.matches]
        for seed in range(30):
            done = [m[0] for m in random.Random(seed).sample(full, 7)]      # one side of seven matches was played
            rounds, unmatched = rotation.remaining_rotation(players, done)
            matches = [m for r in rounds for m in r.matches]
            for a, b in matches:
                self.assertEqual(len(set(a + b)), 4)
            self.assertEqual(len(matches) * 2 + len(unmatched) + len(done), 28)


class DecisionTests(Base):
    teams_n = 5

    def test_a_decision_is_not_reused_for_other_numbers(self):
        w = make_meeting(self.event, 1)
        self.send(w, matches_per_entry='2', total_matches='4', target_choice='use_total')
        self.assertEqual((self.target(w)['ready'], self.target(w)['total']), (True, 4))
        self.send(w, matches_per_entry='3', total_matches='9', target_choice='use_total')      # left as it was
        self.assertFalse(self.target(w)['ready'])
        self.assertEqual(MeetingPlan.objects.get(meeting=w).target_choice, '')

    def test_picking_the_same_decision_again_counts(self):
        w = make_meeting(self.event, 1)
        self.send(w, matches_per_entry='2', total_matches='4', target_choice='use_total')
        self.send(w, matches_per_entry='3', total_matches='9', target_choice='use_total', choice_picked='1')
        self.assertEqual((self.target(w)['ready'], self.target(w)['total']), (True, 9))

    def test_saving_again_without_changes_keeps_the_decision(self):
        w = make_meeting(self.event, 1)
        for _ in range(2):
            self.send(w, matches_per_entry='2', total_matches='4', target_choice='use_total')
        self.assertEqual(self.target(w)['total'], 4)

    def test_copied_week_keeps_it_only_for_the_same_numbers(self):
        w = make_meeting(self.event, 1)
        self.send(w, matches_per_entry='2', total_matches='4', target_choice='use_total')
        w2 = scheduling.copy_meeting(self.fresh(w))
        self.assertEqual(self.target(w2)['total'], 4)
        w2.plans.update(matches_per_entry=3, total_matches=9)
        self.assertFalse(self.target(w2)['ready'])
        self.assertIn('different numbers', ' '.join(scheduling.analyze_meeting(w2)['divisions'][0]['notes']))

    def test_roster_change_asks_again(self):
        w = make_meeting(self.event, 1)
        self.send(w, matches_per_entry='1', target_choice='down')
        self.assertTrue(self.target(w)['ready'])
        add_teams(self.div, 2, prefix='n')
        self.assertFalse(self.target(w)['ready'])

    def test_older_decisions_are_tied_to_their_numbers_when_generated(self):
        w = make_meeting(self.event, 1, matches_per_entry=2, total_matches=4, target_choice='use_total')
        scheduling.generate_meeting(w)
        w.plans.update(matches_per_entry=3, total_matches=9)
        self.assertFalse(self.target(w)['ready'])

    def test_live_preview_agrees_with_saving(self):
        w = make_meeting(self.event, 1)
        self.send(w, matches_per_entry='2', total_matches='4', target_choice='use_total')
        url = reverse('events:org_meeting_analyze', args=[self.event.slug, 1])
        for picked, ready in (('', False), ('1', True)):
            data = self.form(w, matches_per_entry='3', total_matches='9', target_choice='use_total', choice_picked=picked)
            self.assertEqual(self.client.post(url, data).json()['divisions'][0]['target']['ready'], ready)

    def test_decision_in_a_preview_is_published_with_it(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        self.send(w, 'generate', matches_per_entry='2', total_matches='4', target_choice='use_total')
        p = self.fresh(w).proposal
        self.assertEqual(p['blocking'], [])
        proposals.publish(w, p['review']['digest'])
        self.assertEqual(self.target(w)['total'], 4)
        self.assertEqual(w.matches.count(), 4)
        w.plans.update(matches_per_entry=3, total_matches=9)
        self.assertFalse(self.target(w)['ready'])


class PairingRequestTests(Base):
    def add(self, meeting, a, b, **plan):
        p = meeting.plans.get()
        return self.send(meeting, f'pair-{p.pk}', {f'rp{p.pk}-entry_a': a.pk, f'rp{p.pk}-entry_b': b.pk}, **plan)

    def test_adding_a_pairing_keeps_what_was_typed(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        r = self.add(w, self.teams[0], self.teams[1], matches_per_entry='3', total_matches='9')
        self.assertContains(r, 'not saved yet')
        form = r.context['plan_rows'][0]['form']
        self.assertEqual((form['matches_per_entry'].value(), form['total_matches'].value()), ('3', '9'))
        self.assertEqual(r.context['analysis']['total'], 9)
        self.assertEqual(w.plans.get().matches_per_entry, 2)
        self.assertEqual(w.plans.get().requested.count(), 1)

    def test_removing_a_pairing_keeps_what_was_typed(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        rp = w.plans.get().requested.create(entry_a=self.teams[0], entry_b=self.teams[1])
        r = self.send(w, f'unpair-{rp.pk}', matches_per_entry='3')
        self.assertEqual(r.context['plan_rows'][0]['form']['matches_per_entry'].value(), '3')
        self.assertFalse(w.plans.get().requested.exists())

    def test_published_week_is_not_changed_by_adding_a_pairing(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        scheduling.generate_meeting(w)
        scheduling.publish_meeting(w)
        before = sorted(w.matches.values_list('pk', 'slot_index', 'court'))
        self.add(w, self.teams[0], self.teams[1], matches_per_entry='3')
        self.assertEqual(sorted(w.matches.values_list('pk', 'slot_index', 'court')), before)
        self.assertEqual(self.fresh(w).courts, 4)

    def test_same_pairing_twice_or_same_team_is_refused(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        self.add(w, self.teams[0], self.teams[1])
        self.assertContains(self.add(w, self.teams[1], self.teams[0]), 'already requested')
        self.assertContains(self.add(w, self.teams[2], self.teams[2]), 'two different teams')
        self.assertEqual(w.plans.get().requested.count(), 1)

    def test_pairings_of_another_event_cannot_be_touched(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        other = make_event(make_user('rival', organizer=True), name='Other')
        div = make_division(other, capacity=4)
        x, y = add_teams(div, 2, prefix='z')
        ow = make_meeting(other, 1)
        rp = ow.plans.get().requested.create(entry_a=x, entry_b=y)
        self.send(w, f'unpair-{rp.pk}')
        self.assertEqual(self.send(w, f'pair-{ow.plans.get().pk}').status_code, 404)
        self.add(w, x, y)
        self.assertEqual((ow.plans.get().requested.count(), w.plans.get().requested.count()), (1, 0))

    def test_requested_pairing_of_an_absent_team_says_why(self):
        w = make_meeting(self.event, 1, matches_per_entry=1, target_choice='down')
        plan = w.plans.get()
        plan.requested.create(entry_a=self.teams[0], entry_b=self.teams[1])
        plan.absent.add(self.teams[0])
        scheduling.generate_meeting(w)
        self.assertIn('(not attending)', ' '.join(review.review(self.fresh(w))['warnings']))

    def test_enter_in_a_field_saves_settings(self):
        w = make_meeting(self.event, 1, matches_per_entry=2)
        html = self.client.get(reverse('events:org_meeting', args=[self.event.slug, 1])).content.decode()
        form = html[html.index('id="planner-form"'):]
        first = form[form.index('<button'):].split('>')[0]
        self.assertIn('value="save"', first)
