from django import forms
from django.db.models import Q

from competition.standings import CRITERIA, DEFAULT_TIEBREAKERS, REPEATS
from users.models import OrganizerRequest

from .models import City, Club, Division, Entry, Event, EventRole, Match, Meeting, MeetingPlan, Sport

DATE = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
TIME = forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')


class OrganizerRequestForm(forms.ModelForm):
    class Meta:
        model = OrganizerRequest
        fields = ['organization', 'location', 'note']
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}
        labels = {'note': 'Anything we should know (optional)'}
        help_texts = {'location': 'Venue, or city and state.'}


class EventForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = ['sport', 'name', 'kind', 'host_club', 'venue', 'address', 'city', 'start_date', 'end_date',
                  'description', 'visibility', 'status', 'registration_status', 'player_scoring', 'forfeit_points',
                  'ranking_basis']
        widgets = {'start_date': DATE, 'end_date': DATE, 'description': forms.Textarea(attrs={'rows': 3})}
        labels = {'registration_status': 'Registration', 'status': 'Event status',
                  'ranking_basis': 'Primary ranking method', 'venue': 'Venue (where it is played)',
                  'player_scoring': 'Players may enter scores for their own matches'}
        help_texts = {'address': 'Street, city and state, so map directions work.',
                      'ranking_basis': 'Win-loss record uses win percentage, so it stays fair when some play more matches than others.'}

    TIEBREAKS = [f'tiebreak_{i}' for i in range(1, 5)]

    def __init__(self, *args, clubs=None, **kwargs):
        """``clubs``: the clubs the creator may host for. The host club cannot change after creation."""
        super().__init__(*args, **kwargs)
        host = self.fields['host_club']
        host.empty_label = None
        if self.instance.pk:
            host.queryset = Club.objects.filter(pk=self.instance.host_club_id)
            host.disabled = True
            host.help_text = 'The host club cannot be changed after the event is created.'
        else:
            host.queryset = clubs if clubs is not None else Club.objects.none()
            first = host.queryset.first()
            if first and not self.is_bound:      # most events are played at the club's own courts
                self.initial.setdefault('host_club', first.pk)
                self.initial.setdefault('venue', first.name)
                self.initial.setdefault('address', first.address)
                self.initial.setdefault('city', first.city_id)
        city = self.fields['city']
        city.required = True
        city.queryset = City.objects.filter(Q(is_active=True) | Q(pk=self.instance.city_id))
        city.empty_label = 'Choose the venue’s city'
        if self.instance.pk and not self.instance.city_id:
            city.help_text = 'Needs review: choose the city where this event is played so nearby players can find it.'
        offered = Sport.objects.filter(Q(is_active=True) | Q(pk=self.instance.sport_id))
        self.fields['sport'].queryset = offered
        self.fields['sport'].empty_label = None
        if offered.count() < 2:
            del self.fields['sport']     # nothing to choose: the event keeps or gets the only sport
        if self.instance.pk and self.instance.play_started:
            if 'sport' in self.fields:
                self.fields['sport'].disabled = True
            self.fields['kind'].disabled = True
            self.fields['kind'].help_text = 'Locked: play has started.'
        # Earlier head-to-head rule, if an event with no results left still has it.
        chosen = ['h2h' if k == 'h2h_wins' else k for k in self.instance.tiebreakers]
        chosen = [k for k in dict.fromkeys(chosen) if k in CRITERIA]
        options = [('', 'None')] + [(k, words[1].split(' (')[0].split(' among')[0]) for k, words in CRITERIA.items()]
        for i, name in enumerate(self.TIEBREAKS):
            self.fields[name] = forms.ChoiceField(label=f'Tiebreaker {i + 1}', choices=options, required=False,
                                                  initial=chosen[i] if i < len(chosen) else '')
        self.ranking_locked = self.instance.ranking_locked
        if self.ranking_locked:
            for name in ['ranking_basis', 'forfeit_points', *self.TIEBREAKS]:
                self.fields[name].disabled = True
            self.fields['forfeit_points'].help_text = 'Locked: play has started, and it counts in the standings.'

    @property
    def main_fields(self):
        return [f for f in self if f.name not in ('ranking_basis', *self.TIEBREAKS)]

    @property
    def tiebreak_fields(self):
        return [self[n] for n in self.TIEBREAKS]

    def clean(self):
        data = super().clean()
        s, e = data.get('start_date'), data.get('end_date')
        if s and e and e < s:
            self.add_error('end_date', 'End date is before the start date.')
        if not self.ranking_locked:
            self._clean_tiebreakers(data)
        return data

    def _clean_tiebreakers(self, data):
        basis = data.get('ranking_basis')
        if basis not in DEFAULT_TIEBREAKERS:
            return
        if not any(self.add_prefix(n) in self.data for n in self.TIEBREAKS):      # not part of this form post
            if not self.instance.pk:
                self.instance.tiebreakers = list(DEFAULT_TIEBREAKERS[basis])
            return
        picked = []
        for name in self.TIEBREAKS:
            key = data.get(name)
            if not key:
                continue
            if key in picked:
                self.add_error(name, 'Already used above. Choose each tiebreaker once.')
            elif key in REPEATS[basis]:
                self.add_error(name, 'This is already the primary ranking method.')
            else:
                picked.append(key)
        if not self.errors:
            self.instance.tiebreakers = picked


class DivisionForm(forms.ModelForm):
    class Meta:
        model = Division
        fields = ['level', 'category', 'format', 'capacity', 'playoff_size', 'eligibility_note']
        labels = {'capacity': 'Capacity (teams for fixed doubles, players for a scramble)',
                  'playoff_size': 'Finish with'}

    def __init__(self, *args, event=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.event = event or getattr(self.instance, 'event', None)
        if self.instance.pk and self.instance.matches.exists():
            self.fields['format'].disabled = True
            self.fields['format'].help_text = 'Locked: matches exist for this division.'
        if self.instance.pk and self.instance.seeds_published:
            self.fields['playoff_size'].disabled = True
            self.fields['playoff_size'].help_text = 'Locked: seeds are published.'

    def clean(self):
        data = super().clean()
        cap = data.get('capacity')
        if self.instance.pk and cap is not None and cap < self.instance.spots_taken:
            self.add_error('capacity', f'{self.instance.spots_taken} spots are already taken.')
        if data.get('format') == Division.SCRAMBLE and data.get('playoff_size'):
            self.add_error('playoff_size', 'Playoff brackets are for fixed teams. Scrambles finish on the leaderboard.')
        if cap is not None and cap < 2:
            self.add_error('capacity', 'Capacity must be at least 2.')
        return data


class MeetingForm(forms.ModelForm):
    class Meta:
        model = Meeting
        fields = ['label', 'date', 'start_time', 'end_time', 'courts', 'slot_minutes', 'rest_minutes']
        widgets = {'date': DATE, 'start_time': TIME, 'end_time': TIME}
        labels = {'label': 'Name (optional)', 'slot_minutes': 'Match slot (minutes, incl. changeover)',
                  'rest_minutes': 'Minimum rest between matches (minutes)'}

    def clean(self):
        data = super().clean()
        s, e = data.get('start_time'), data.get('end_time')
        if s and e and e <= s:
            self.add_error('end_time', 'End time must be after the start time.')
        if data.get('courts') == 0:
            self.add_error('courts', 'At least one court is needed.')
        if data.get('slot_minutes') is not None and data['slot_minutes'] < 5:
            self.add_error('slot_minutes', 'Slots must be at least 5 minutes.')
        return data


class PlanForm(forms.ModelForm):
    absent = forms.ModelMultipleChoiceField(queryset=Entry.objects.none(), required=False,
                                            widget=forms.CheckboxSelectMultiple,
                                            label='Not attending this meeting')
    # Set by the page when the director picks a decision, so an old one is never reused by accident.
    choice_picked = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = MeetingPlan
        fields = ['rule', 'matches_per_entry', 'total_matches', 'target_choice', 'rematch_policy', 'absent']
        labels = {'rule': 'Who plays whom', 'matches_per_entry': 'Matches per participant',
                  'total_matches': 'Total matches this meeting', 'target_choice': 'When numbers do not fit',
                  'rematch_policy': 'Rematches'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        division = self.instance.division
        self.fields['absent'].queryset = division.active_entries().with_names()
        self.fields['absent'].label_from_instance = lambda e: e.name
        rules = [c for c in MeetingPlan.RULE_CHOICES
                 if (c[0] == 'rotation') == division.is_scramble or c[0] == 'count']
        self.fields['rule'].choices = rules
        unit = division.unit
        self.fields['matches_per_entry'].label = f'Matches per {unit}'
        self.fields['matches_per_entry'].widget.attrs.update({'min': 1, 'inputmode': 'numeric'})
        self.fields['total_matches'].widget.attrs.update({'min': 1, 'inputmode': 'numeric'})
        if division.is_scramble:
            self.fields['rematch_policy'].label = 'Repeat partners/opponents'

    def save(self, commit=True):
        from .services.scheduling import choice_basis
        data, plan = self.cleaned_data, self.instance
        active = plan.division.active_entries().exclude(pk__in=[e.pk for e in data['absent']]).count()
        basis = choice_basis(data['rule'], data['matches_per_entry'], data['total_matches'], active)
        chosen_now = data['choice_picked'] == '1' or data['target_choice'] != self.initial.get('target_choice', '')
        if not data['target_choice']:
            plan.choice_basis = ''
        elif chosen_now:
            plan.choice_basis = basis
        elif plan.choice_basis and plan.choice_basis != basis:
            plan.target_choice = plan.choice_basis = ''      # it was a decision about other numbers
        return super().save(commit)


class RequestedPairingForm(forms.Form):
    # Its fields sit inside the planner's one big form. A browser-required empty select there would
    # silently block "Save settings" and "Generate"; the server checks them when "Add pairing" is used.
    use_required_attribute = False

    entry_a = forms.ModelChoiceField(queryset=Entry.objects.none(), label='Team')
    entry_b = forms.ModelChoiceField(queryset=Entry.objects.none(), label='vs')

    def __init__(self, *args, division=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = division.active_entries().with_names()
        for f in ('entry_a', 'entry_b'):
            self.fields[f].queryset = qs
            self.fields[f].label_from_instance = lambda e: e.name

    def clean(self):
        data = super().clean()
        if data.get('entry_a') and data.get('entry_a') == data.get('entry_b'):
            raise forms.ValidationError('Pick two different teams.')
        return data


class MatchEditForm(forms.ModelForm):
    slot_index = forms.TypedChoiceField(coerce=int, required=False, empty_value=None, label='Time')
    court = forms.TypedChoiceField(coerce=int, required=False, empty_value=None)

    class Meta:
        model = Match
        fields = ['slot_index', 'court', 'a1', 'a2', 'b1', 'b2', 'reschedule_note']
        labels = {'a1': 'Side A', 'a2': 'Side A partner', 'b1': 'Side B', 'b2': 'Side B partner',
                  'reschedule_note': 'Reschedule note (shown to players)'}

    def __init__(self, *args, meeting=None, division=None, moving=False, **kwargs):
        super().__init__(*args, **kwargs)
        meeting = self.meeting = meeting or self.instance.meeting
        division = division or self.instance.division
        times = [(s, t.strftime('%I:%M %p').lstrip('0')) for s, t in enumerate(meeting.slot_times())]
        last = None if moving else self.instance.slot_index
        if last is not None and last >= len(times):
            times.append((last, meeting.slot_time(last).strftime('%I:%M %p').lstrip('0') + ' (outside window)'))
        self.fields['slot_index'].choices = [('', '— Unscheduled —')] + times
        self.fields['court'].choices = [('', '—')] + [(c, f'Court {c}') for c in range(1, meeting.courts + 1)]
        qs = Entry.objects.filter(division=division).filter(status=Entry.ACTIVE) | Entry.objects.filter(
            pk__in=[x for x in (self.instance.a1_id, self.instance.a2_id, self.instance.b1_id,
                                self.instance.b2_id) if x])
        for f in ('a1', 'a2', 'b1', 'b2'):
            self.fields[f].queryset = qs.distinct().with_names()
            self.fields[f].label_from_instance = lambda e: e.name + ('' if e.is_active else ' (withdrawn)')
        if not division.is_scramble:
            del self.fields['a2']
            del self.fields['b2']
            self.fields['a1'].label, self.fields['b1'].label = 'Team A', 'Team B'
        else:
            self.fields['a1'].label, self.fields['a2'].label = 'Side A player', 'Side A partner'
            self.fields['b1'].label, self.fields['b2'].label = 'Side B player', 'Side B partner'
        for f in ('a1', 'b1'):
            # Later playoff rounds wait for their winners, so an empty side may stay empty.
            self.fields[f].required = self.instance.stage == Match.POOL or bool(getattr(self.instance, f + '_id'))
        if moving:      # only the time and court change
            for f in ('a1', 'a2', 'b1', 'b2'):
                self.fields.pop(f, None)
            for f in ('slot_index', 'court'):
                self.initial[f] = None
                self.fields[f].required = True

    def clean(self):
        data = super().clean()
        picked = [data.get(f) for f in ('a1', 'a2', 'b1', 'b2') if data.get(f)]
        if len(picked) != len(set(picked)):
            raise forms.ValidationError('The same team or player appears twice in this match.')
        if (data.get('slot_index') is None) != (data.get('court') is None):
            raise forms.ValidationError('Choose both a time and a court, or neither.')
        if self.instance.stage == Match.PLAYOFF and data.get('slot_index') is not None:
            self._check_round_order((self.meeting.date, self.meeting.slot_time(data['slot_index'])))
        return data

    def _check_round_order(self, when):
        me = self.instance
        for o in (Match.objects.filter(division_id=me.division_id, stage=Match.PLAYOFF, slot_index__isnull=False,
                                       meeting__isnull=False).exclude(pk=me.pk).select_related('meeting')):
            gap = me.playoff_round - o.playoff_round
            other = (o.meeting.date, o.start_time)
            if gap > 0 and o.bracket_position >> gap == me.bracket_position and other >= when:
                raise forms.ValidationError('This must be after the match that decides who plays in it.')
            if gap < 0 and me.bracket_position >> -gap == o.bracket_position and other <= when:
                raise forms.ValidationError('This must be before the next playoff round.')


class NewDateForm(forms.Form):
    date = forms.DateField(widget=DATE)
    start_time = forms.TimeField(widget=TIME, label='Start time')
    court = forms.IntegerField(min_value=1, initial=1)


class JoinForm(forms.Form):
    division = forms.ModelChoiceField(queryset=Division.objects.none(), widget=forms.RadioSelect,
                                      empty_label=None)
    partner = forms.CharField(required=False, max_length=120, label='Partner’s name or email',
                              help_text='Use their email if they have an account, and they will be asked to accept. Otherwise enter their name.')
    team_name = forms.CharField(required=False, max_length=80, label='Team name (optional)')
    confirm = forms.BooleanField(required=False)      # needed only when the division states who may enter

    def __init__(self, *args, divisions=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['division'].queryset = divisions
        self.fields['division'].label_from_instance = (
            lambda d: f'{d.name} · {"Scramble" if d.is_scramble else "Fixed doubles"} · {d.spots_label}')

    def clean(self):
        data = super().clean()
        d = data.get('division')
        if d and not d.is_scramble and not (data.get('partner') or '').strip():
            self.add_error('partner', 'Fixed doubles needs a partner.')
        if d and d.eligibility_note and not data.get('confirm'):
            self.add_error('confirm', 'Tick the box to confirm you meet the entry rules.')
        return data


class StaffEntryForm(forms.Form):
    player_email = forms.EmailField(label='Player email (must have an account)')
    partner = forms.CharField(required=False, max_length=120, label='Partner name or email (fixed doubles)')
    team_name = forms.CharField(required=False, max_length=80)


class StaffForm(forms.Form):
    email = forms.EmailField()
    role = forms.ChoiceField(choices=EventRole.ROLE_CHOICES)


class ScoreForm(forms.Form):
    score_a = forms.IntegerField(min_value=0, max_value=99,
                                 widget=forms.NumberInput(attrs={'inputmode': 'numeric', 'class': 'score-input'}))
    score_b = forms.IntegerField(min_value=0, max_value=99,
                                 widget=forms.NumberInput(attrs={'inputmode': 'numeric', 'class': 'score-input'}))


class SubstituteForm(forms.Form):
    slot = forms.ChoiceField(choices=[('player1', 'Player 1'), ('player2', 'Player 2 / partner')],
                             widget=forms.RadioSelect, initial='player2')
    substitute = forms.CharField(max_length=120, label='Substitute’s email (or name for a guest partner)')
