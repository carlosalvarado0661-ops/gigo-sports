"""The week planner submits like a browser would: nothing empty-and-required blocks Save or Generate.

A browser refuses to send a form while any field marked `required` is empty, and says so only
in a small bubble next to that field. The planner is one big form that also holds the
"Add pairing" dropdowns, so those must never be marked required.
"""
from datetime import timedelta
from html.parser import HTMLParser

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events.models import Meeting
from .factories import PASSWORD, add_teams, make_division, make_event, make_meeting, make_user


class PlannerForm(HTMLParser):
    """The fields of <form id="planner-form"> and the values a browser would send by default."""

    def __init__(self):
        super().__init__()
        self.inside, self.depth = False, 0
        self.fields, self.required_empty = [], []
        self._select = self._textarea = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form' and a.get('id') == 'planner-form':
            self.inside, self.depth = True, 1
            return
        if not self.inside:
            return
        if tag == 'form':
            self.depth += 1
        name = a.get('name')
        if tag == 'input' and name and a.get('type') not in ('submit', 'button'):
            if a.get('type') in ('checkbox', 'radio') and 'checked' not in a:
                value = None
            else:
                value = a.get('value', '')
            if value is not None:
                self.fields.append((name, value))
            if 'required' in a and not value:
                self.required_empty.append(name)
        elif tag == 'select' and name:
            self._select = {'name': name, 'required': 'required' in a, 'value': None, 'first': None,
                            'multiple': 'multiple' in a}
        elif tag == 'option' and self._select is not None:
            value = a.get('value', '')
            if self._select['first'] is None:
                self._select['first'] = value
            if 'selected' in a:
                if self._select['multiple']:
                    self.fields.append((self._select['name'], value))
                else:
                    self._select['value'] = value
        elif tag == 'textarea' and name:
            self._textarea = [name, 'required' in a, '']

    def handle_data(self, data):
        if self._textarea is not None:
            self._textarea[2] += data

    def handle_endtag(self, tag):
        if not self.inside:
            return
        if tag == 'select' and self._select is not None:
            s = self._select
            if not s['multiple']:
                value = s['value'] if s['value'] is not None else (s['first'] or '')
                self.fields.append((s['name'], value))
                if s['required'] and not value:
                    self.required_empty.append(s['name'])
            self._select = None
        elif tag == 'textarea' and self._textarea is not None:
            name, required, value = self._textarea
            self.fields.append((name, value))
            if required and not value.strip():
                self.required_empty.append(name)
            self._textarea = None
        elif tag == 'form':
            self.depth -= 1
            self.inside = self.depth > 0


class PlannerSubmitTests(TestCase):
    def setUp(self):
        self.director = make_user('director', organizer=True)
        self.event = make_event(self.director, name='Tuesday League')
        self.div = make_division(self.event, capacity=8)
        add_teams(self.div, 6)
        self.week = make_meeting(self.event, 1, courts=4)
        self.client.login(username=self.director.username, password=PASSWORD)
        self.url = reverse('events:org_meeting', args=[self.event.slug, 1])

    def form(self):
        parser = PlannerForm()
        parser.feed(self.client.get(self.url).content.decode())
        return parser

    def test_no_empty_required_field_blocks_the_form(self):
        form = self.form()
        self.assertTrue(any(name.endswith('entry_a') for name, _ in form.fields))   # the pairing dropdowns are there
        self.assertEqual(form.required_empty, [])

    def test_save_settings_as_a_browser_sends_it(self):
        new_date = timezone.localdate() + timedelta(days=12)
        data = {}
        for name, value in self.form().fields:
            data.setdefault(name, []).append(value)
        data['m-date'] = [new_date.isoformat()]
        data['then'] = ['save']
        r = self.client.post(self.url, data, follow=True)
        self.assertContains(r, 'settings saved')
        self.assertEqual(Meeting.objects.get(pk=self.week.pk).date, new_date)

    def test_adding_a_pairing_still_needs_both_teams(self):
        data = {}
        for name, value in self.form().fields:
            data.setdefault(name, []).append(value)
        plan = self.week.plans.get()
        data['then'] = [f'pair-{plan.pk}']
        r = self.client.post(self.url, data, follow=True)
        self.assertContains(r, 'This field is required')
        self.assertFalse(plan.requested.exists())
