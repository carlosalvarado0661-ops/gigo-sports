"""Organizer dashboard: directors and co-admins run events here, not in Django Admin."""
import copy
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .forms import (DivisionForm, EventForm, MatchEditForm, MeetingForm, NewDateForm, OrganizerRequestForm, PlanForm, RequestedPairingForm,
                    ScoreForm, StaffEntryForm, StaffForm, SubstituteForm)
from .models import Division, Entry, Event, EventRole, new_join_code, Match, Meeting, MeetingPlan, RequestedPairing, ScoreAudit
from .permissions import (can_change_staff, can_manage, directed_clubs, is_organizer, manager_required, organizer_clubs,
                          roles_for, scorekeeper_required)
from .services import match_changes, organizers, playoffs, proposals, registration, review, roster, scheduling
from .services.alerts import alerting
from .services.dates import focus_meeting, today
from .services.lineups import snapshot_lineup
from .services.scheduling import fmt_time
from .services.standings import rules_for
from .views import invite_url


def _int_or_none(v):
    try:
        return int(v) if str(v).strip() != '' else None
    except (TypeError, ValueError):
        return None


@login_required
def dashboard(request):
    user = request.user
    events = (Event.objects.filter(Q(director=user) | Q(roles__user=user) | Q(host_club__in=directed_clubs(user)))
              .distinct().order_by('-start_date') if not user.is_superuser else Event.objects.order_by('-start_date'))
    rows = []
    for e in events:
        roles = roles_for(user, e)
        disputes = Match.objects.filter(event=e, disputed=True).count()
        unplaced = Match.objects.filter(event=e, status=Match.SCHEDULED, slot_index__isnull=True,
                                        stage=Match.POOL).count()
        draft = e.meetings.filter(status=Meeting.DRAFT).order_by('number').first()
        rows.append({'event': e, 'roles': roles, 'manage': bool(roles & {'director', 'coadmin'}),
                     'disputes': disputes, 'unplaced': unplaced, 'next_draft': draft,
                     'entries': Entry.objects.filter(division__event=e, status=Entry.ACTIVE).count()})
    if not rows and not is_organizer(user):
        return redirect('events:org_start')
    return render(request, 'events/organize/dashboard.html', {
        'rows': rows, 'can_create': is_organizer(user),
        'pending_organizers': organizers.pending().count() if user.is_superuser else 0})


@login_required
def organizer_start(request):
    """Ask to become an organizer. Only a site admin can say yes."""
    if is_organizer(request.user):
        return redirect('events:org_dashboard')
    req = organizers.request_for(request.user)
    form = OrganizerRequestForm(request.POST or None, initial={
        f: getattr(req, f) for f in ('organization', 'location', 'note')} if req else None)
    if request.method == 'POST' and form.is_valid():
        organizers.ask(request.user, form.cleaned_data, request.build_absolute_uri(reverse('events:org_requests')))
        messages.success(request, 'Request sent. You will see the answer on this page.')
        return redirect('events:org_start')
    return render(request, 'events/organize/start.html', {'form': form, 'req': req})


@login_required
def organizer_requests(request):
    """Site admins approve, add and remove organizers."""
    if not request.user.is_superuser:
        raise Http404
    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action in ('approve', 'decline'):
                req = organizers.decide(request.user, _int_or_none(request.POST.get('request')), action == 'approve')
                messages.success(request, f'{req.organization}: {req.get_status_display().lower()}.')
            elif action == 'add':
                user = organizers.add_by_email(request.user, request.POST.get('email', ''))
                messages.success(request, f'{user.email} can now create events.')
            elif action == 'remove':
                player = organizers.remove(_int_or_none(request.POST.get('user')))
                messages.success(request, f'{player.display_name} can no longer create events.')
        except organizers.OrganizerError as exc:
            messages.error(request, str(exc))
        return redirect('events:org_requests')
    return render(request, 'events/organize/requests.html', {
        'pending': organizers.pending(), 'organizers': organizers.current()})


@login_required
def event_create(request):
    if not is_organizer(request.user):
        raise PermissionDenied('Only organizers can create events.')
    form = EventForm(request.POST or None, clubs=organizer_clubs(request.user))
    if request.method == 'POST' and form.is_valid():
        event = form.save(commit=False)
        event.director = request.user
        event.save()
        messages.success(request, 'Event created. Add a division next.')
        return redirect('events:org_division_new', slug=event.slug)
    return render(request, 'events/organize/event_form.html', {'form': form, 'creating': True})


@manager_required
@alerting
def event_edit(request, event):
    form = EventForm(request.POST or None, instance=event)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except ValidationError as exc:      # a result came in while this page was open
            form.add_error(None, exc)
        else:
            messages.success(request, 'Event settings saved.')
            return redirect('events:org_event', slug=event.slug)
    return render(request, 'events/organize/event_form.html', {'form': form, 'event': event})


@manager_required
def event_hub(request, event):
    divisions = []
    for d in event.divisions.with_spots():
        divisions.append({'d': d, 'taken': d.spots_taken, 'invite': invite_url(request, event, d)})
    meetings = []
    for m in event.meetings.order_by('number').annotate(
            total=Count('matches', filter=~Q(matches__status=Match.CANCELLED)),
            done=Count('matches', filter=Q(matches__status__in=Match.DONE_STATUSES)),
            unplaced=Count('matches', filter=Q(matches__slot_index__isnull=True, matches__status=Match.SCHEDULED))):
        meetings.append({'m': m, 'total': m.total, 'done': m.done, 'unplaced': m.unplaced})
    return render(request, 'events/organize/event_hub.html', {
        'event': event, 'divisions': divisions, 'meetings': meetings,
        'invite_url': invite_url(request, event), 'rules': rules_for(event),
        'disputes': event.matches.filter(disputed=True).with_names(),
        'roles': roles_for(request.user, event),
    })


@require_POST
@manager_required
@alerting
def event_quick(request, event):
    """One-tap toggles from the hub. Registration and event status are independent."""
    what = request.POST.get('what')
    if what == 'registration':
        event.registration_status = Event.REG_CLOSED if event.registration_status == Event.REG_OPEN else Event.REG_OPEN
        event.save(update_fields=['registration_status'])
        if event.has_ended and event.registration_status == Event.REG_OPEN:
            messages.warning(request, 'Registration stays closed because the event’s last day has passed. '
                                      'Change the event dates to open it again.')
        else:
            messages.success(request, f'Registration is now {event.get_registration_status_display().lower()}.')
    elif what == 'status' and request.POST.get('value') in dict(Event.STATUS_CHOICES):
        event.status = request.POST['value']
        event.save(update_fields=['status'])
        messages.success(request, f'Event status: {event.get_status_display()}.')
    elif what == 'new_code' and event.visibility == Event.VIS_PRIVATE:
        event.join_code = new_join_code()
        while Event.objects.filter(join_code=event.join_code).exclude(pk=event.pk).exists():
            event.join_code = new_join_code()
        event.save(update_fields=['join_code'])
        messages.success(request, f'New join code: {event.join_code}. The old code, link and QR code no longer work. '
                                  'Registered players keep their access.')
    elif what == 'player_scoring':
        event.player_scoring = not event.player_scoring
        event.save(update_fields=['player_scoring'])
        messages.success(request, f"Player scoring {'enabled' if event.player_scoring else 'disabled'}.")
    return redirect('events:org_event', slug=event.slug)


# ------------------------------------------------------------------ divisions

@manager_required
def division_form(request, event, division_id=None):
    division = get_object_or_404(Division, pk=division_id, event=event) if division_id else Division(event=event)
    form = DivisionForm(request.POST or None, instance=division, event=event)
    if request.method == 'POST' and form.is_valid():
        d = form.save(commit=False)
        d.event = event
        d.save()
        for m in event.meetings.all():
            scheduling.ensure_plans(m)
        messages.success(request, f'{d.name} saved.')
        return redirect('events:org_event', slug=event.slug)
    return render(request, 'events/organize/division_form.html', {'event': event, 'form': form,
                                                                   'division': division if division_id else None})


# ------------------------------------------------------------------ roster

@manager_required
def roster_view(request, event):
    divisions = []
    for d in event.divisions.with_spots():
        entries = list(d.entries.with_names().select_related('replaces__division', 'replaces__player1__player',
                                                             'replaces__player2__player').order_by('status', 'spot'))
        divisions.append({'d': d, 'entries': entries})
    form = StaffEntryForm(request.POST or None)
    if request.method == 'POST':
        division = get_object_or_404(Division, pk=request.POST.get('division'), event=event)
        if form.is_valid():
            user = get_user_model().objects.filter(email__iexact=form.cleaned_data['player_email']).first()
            if not user:
                messages.error(request, 'No player account uses that email. Ask them to sign up first.')
            else:
                try:
                    entry, created = registration.register(user, division, partner=form.cleaned_data['partner'],
                                                           team_name=form.cleaned_data['team_name'], by_staff=True)
                    messages.success(request, f'Added {entry.name}.' if created else f'{entry.name} was already registered.')
                except registration.RegistrationError as exc:
                    messages.error(request, str(exc))
            return redirect('events:org_roster', slug=event.slug)
    return render(request, 'events/organize/roster.html', {'event': event, 'divisions': divisions, 'form': form})


@manager_required
@alerting
def withdraw_view(request, event, entry_id):
    entry = get_object_or_404(Entry, pk=entry_id, division__event=event)
    preview = roster.withdraw_preview(entry)
    if request.method == 'POST':
        try:
            applied = roster.withdraw(entry, request.user)
        except roster.RosterError as exc:
            messages.error(request, str(exc))
        else:
            parts = [f"{entry.name} withdrawn. Played results kept; {applied['forfeit']} remaining match(es) "
                     f"won by the opponents by default."]
            if applied['remove']:
                parts.append(f"{applied['remove']} removed from draft weeks; generate those drafts again.")
            messages.success(request, ' '.join(parts))
        return redirect('events:org_roster', slug=event.slug)
    return render(request, 'events/organize/withdraw.html', {'event': event, 'entry': entry, **preview})


@manager_required
@alerting
def substitute_view(request, event, entry_id):
    entry = get_object_or_404(Entry, pk=entry_id, division__event=event, status=Entry.ACTIVE)
    form = SubstituteForm(request.POST or None)
    if entry.division.is_scramble:
        form.fields['slot'].choices = [('player1', 'Player')]
        form.fields['slot'].initial = 'player1'
    preview = None
    if request.method == 'POST' and form.is_valid():
        try:
            if request.POST.get('confirm') == '1':
                new = roster.substitute(entry, form.cleaned_data['slot'], form.cleaned_data['substitute'], request.user)
                messages.success(request, f'Substitution applied. Completed results keep their original players. '
                                          f'Now: {new.name}.')
                return redirect('events:org_roster', slug=event.slug)
            preview = roster.substitute_preview(entry, form.cleaned_data['slot'], form.cleaned_data['substitute'])
            preview['blocked'] = any(c['hard'] for c in preview['clashes'])
        except roster.RosterError as exc:
            messages.error(request, str(exc))
    return render(request, 'events/organize/substitute.html', {'event': event, 'entry': entry, 'form': form,
                                                                'preview': preview})


# ------------------------------------------------------------------ meetings / planner

@manager_required
def meeting_new(request, event):
    last = event.meetings.order_by('-number').first()
    if request.method == 'POST' and request.POST.get('copy') and last:
        new = scheduling.copy_meeting(last)
        messages.success(request, f'{new.title} created as a copy of {last.title}. Edit anything for this week.')
        return redirect('events:org_meeting', slug=event.slug, number=new.number)
    initial = {}
    if last:
        initial = {'start_time': last.start_time, 'end_time': last.end_time, 'courts': last.courts,
                   'slot_minutes': last.slot_minutes, 'rest_minutes': last.rest_minutes,
                   'date': last.date + timedelta(days=7)}
    else:
        initial = {'date': event.start_date}
    form = MeetingForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        m = form.save(commit=False)
        m.event = event
        m.number = (last.number + 1) if last else 1
        m.save()
        scheduling.ensure_plans(m)
        messages.success(request, f'{m.title} created. Set targets for each division, then generate a draft.')
        return redirect('events:org_meeting', slug=event.slug, number=m.number)
    return render(request, 'events/organize/meeting_new.html', {'event': event, 'form': form, 'last': last})


def _get_meeting(event, number):
    return get_object_or_404(Meeting, event=event, number=number)


@manager_required
@alerting
def meeting_planner(request, event, number):
    meeting = _get_meeting(event, number)
    scheduling.ensure_plans(meeting)
    plans = list(meeting.plans.select_related('division').order_by('division__level', 'division__category'))
    proposal = meeting.proposal if meeting.is_published else None
    if proposal and request.method != 'POST':      # keep showing what the director proposed
        mform, pforms, overrides, mv = _proposed_forms(meeting, plans, proposal)
    else:
        mform = MeetingForm(request.POST or None, instance=meeting, prefix='m')
        pforms = [PlanForm(request.POST or None, instance=p, prefix=f'p{p.pk}') for p in plans]
        overrides = mv = None
    then = request.POST.get('then', '')
    pair_forms = {p.pk: RequestedPairingForm(division=p.division, prefix=f'rp{p.pk}') for p in plans}
    if request.method == 'POST' and then.startswith(('pair-', 'unpair-')):
        # Pairings are saved at once; everything else typed on the page stays as typed.
        _change_pairing(request, meeting, plans, then, pair_forms)
        overrides, mv = _form_values(request, meeting)
        meeting = _get_meeting(event, number)
    elif request.method == 'POST':
        if mform.is_valid() and all(f.is_valid() for f in pforms):
            def save():
                mform.save()
                for f in pforms:
                    f.save()
            if request.POST.get('then') == 'generate' and meeting.is_published:
                return _do_generate(request, event, meeting, save)
            try:
                scheduling.save_settings(meeting, save)
            except scheduling.ScheduleConflict as exc:
                messages.error(request, f'Not saved, because players can already see this schedule: {exc}. '
                                        f'Use “Preview new schedule” instead.')
                meeting = _get_meeting(event, number)      # show the live week; the forms keep what was typed
                overrides, mv = _form_values(request, meeting)
            else:
                messages.success(request, f'{meeting.title} settings saved (this meeting only).')
                if request.POST.get('then') == 'generate':
                    return _do_generate(request, event, meeting)
                return redirect('events:org_meeting', slug=event.slug, number=meeting.number)
        else:
            messages.error(request, 'Please fix the highlighted fields.')
            meeting = _get_meeting(event, number)
            overrides, mv = _form_values(request, meeting)
    analysis = scheduling.analyze_meeting(meeting, overrides, mv)
    grid = scheduling.meeting_grid(meeting)
    conflicts = scheduling.meeting_conflicts(meeting)
    a_by_plan = {d['plan_id']: d for d in analysis['divisions']}
    plan_rows = [{'plan': p, 'form': f, 'analysis': a_by_plan.get(p.pk), 'pair_form': pair_forms[p.pk],
                  'requested': list(p.requested.prefetch_related(
                      Prefetch('entry_a', queryset=Entry.objects.with_names()), Prefetch('entry_b', queryset=Entry.objects.with_names())))}
                 for p, f in zip(plans, pforms)]
    done = meeting.matches.filter(status__in=Match.DONE_STATUSES).count()
    return render(request, 'events/organize/planner.html', {
        'event': event, 'meeting': meeting, 'mform': mform, 'plan_rows': plan_rows, 'analysis': analysis,
        'grid': grid, 'conflicts': conflicts, 'report': meeting.report or {},
        'review': review.review(meeting, conflicts=conflicts),
        'proposal': proposal, 'proposal_rows': _proposal_rows(proposal),
        'hard_conflicts': [c for c in conflicts if c['hard']],
        'meetings': event.meetings.order_by('number'), 'done_count': done,
        'match_count': meeting.matches.exclude(status=Match.CANCELLED).count(),
    })


def _change_pairing(request, meeting, plans, then, pair_forms):
    what, _, pk = then.partition('-')
    if what == 'unpair':
        if RequestedPairing.objects.filter(pk=_int_or_none(pk), plan__meeting=meeting).delete()[0]:
            messages.success(request, 'Requested pairing removed.')
        return
    plan = next((p for p in plans if str(p.pk) == pk), None)
    if plan is None:
        raise Http404
    if plan.division.is_scramble:
        messages.error(request, 'Scrambles rotate partners, so pairings cannot be requested.')
        return
    form = RequestedPairingForm(request.POST, division=plan.division, prefix=f'rp{plan.pk}')
    if not form.is_valid():
        pair_forms[plan.pk] = form
        messages.error(request, ' '.join(str(e) for errs in form.errors.values() for e in errs))
        return
    a, b = form.cleaned_data['entry_a'], form.cleaned_data['entry_b']
    if plan.requested.filter(Q(entry_a=a, entry_b=b) | Q(entry_a=b, entry_b=a)).exists():
        messages.info(request, 'That pairing is already requested.')
        return
    plan.requested.create(entry_a=a, entry_b=b)
    messages.success(request, f'Requested pairing added: {a} vs {b}. Other changes on this page are not saved yet.')


def _proposed_forms(meeting, plans, proposal):
    shown = copy.copy(meeting)
    for f, value in proposal['settings'].items():
        setattr(shown, f, Meeting._meta.get_field(f).to_python(value))
    pforms, overrides = [], {}
    for p in plans:
        values = proposal['plans'].get(str(p.pk), {})
        plan, absent = copy.copy(p), values.get('absent', [])
        for f in proposals.PLAN:
            if f in values:
                setattr(plan, f, values[f])
        pforms.append(PlanForm(instance=plan, prefix=f'p{p.pk}', initial={'absent': absent}))
        overrides[p.pk] = {**{f: values[f] for f in proposals.PLAN if f in values},
                           'roster_count': p.division.active_entries().exclude(pk__in=absent).count()}
    mv = {'courts': shown.courts, 'window': shown.window_minutes, 'slot': shown.slot_minutes, 'rest': shown.rest_minutes}
    return MeetingForm(instance=shown, prefix='m'), pforms, overrides, mv


def _proposal_rows(proposal):
    rows = {}
    for m in (proposal or {}).get('matches', []):
        rows.setdefault(m['time'] or 'Unscheduled', []).append(m)
    return list(rows.items())


@require_POST
@manager_required
@alerting
def meeting_proposal(request, event, number):
    meeting = _get_meeting(event, number)
    if request.POST.get('action') == 'publish':
        try:
            proposals.publish(meeting, request.POST.get('confirm', ''))
            messages.success(request, f'{meeting.title} updated. Players now see the new schedule.')
        except proposals.ProposalError as exc:
            messages.error(request, str(exc))
            return redirect(reverse('events:org_meeting', args=[event.slug, number]) + '#proposal')
    else:
        proposals.discard(meeting)
        messages.info(request, 'Proposed changes discarded. The published schedule is unchanged.')
    return redirect('events:org_meeting', slug=event.slug, number=meeting.number)


@require_POST
@manager_required
def meeting_analyze(request, event, number):
    """Live preview of targets for unsaved form values (JSON)."""
    meeting = _get_meeting(event, number)
    return JsonResponse(scheduling.analyze_meeting(meeting, *_form_values(request, meeting)))


def _form_values(request, meeting):
    """(plan overrides, meeting overrides) from posted, possibly unsaved, planner fields."""
    overrides = {}
    for p in meeting.plans.select_related('division'):
        pre = f'p{p.pk}-'
        absent = request.POST.getlist(pre + 'absent')
        choice = request.POST.get(pre + 'target_choice', '')
        picked = request.POST.get(pre + 'choice_picked') == '1' or choice != p.target_choice
        overrides[p.pk] = {
            'rule': request.POST.get(pre + 'rule', p.rule),
            'matches_per_entry': _int_or_none(request.POST.get(pre + 'matches_per_entry')),
            'total_matches': _int_or_none(request.POST.get(pre + 'total_matches')),
            'target_choice': choice, 'choice_basis': '' if picked else p.choice_basis,
            'rematch_policy': request.POST.get(pre + 'rematch_policy', p.rematch_policy),
            'roster_count': p.division.active_entries().exclude(pk__in=[a for a in absent if a.isdigit()]).count(),
        }
    mv = {}
    courts = _int_or_none(request.POST.get('m-courts'))
    slot = _int_or_none(request.POST.get('m-slot_minutes'))
    rest = _int_or_none(request.POST.get('m-rest_minutes'))
    start, end = request.POST.get('m-start_time'), request.POST.get('m-end_time')
    if courts:
        mv['courts'] = courts
    if slot:
        mv['slot'] = slot
    if rest is not None:
        mv['rest'] = rest
    if start and end:
        try:
            sh, sm = [int(x) for x in start.split(':')[:2]]
            eh, em = [int(x) for x in end.split(':')[:2]]
            mv['window'] = max(0, (eh * 60 + em) - (sh * 60 + sm))
        except ValueError:
            pass
    return overrides, mv


def _do_generate(request, event, meeting, save=None):
    if meeting.is_published:
        proposal = proposals.propose(meeting, save)
        if proposal['blocking']:
            messages.warning(request, 'The new schedule has problems. Players still see the current one.')
        else:
            messages.success(request, 'New schedule ready to review. Players still see the current one until you publish it.')
        return redirect(reverse('events:org_meeting', args=[event.slug, meeting.number]) + '#proposal')
    report = scheduling.generate_meeting(meeting)
    if report['problems']:
        messages.warning(request, 'Draft generated with problems — see the report below.')
    else:
        messages.success(request, 'Draft schedule generated. Review it, edit if needed, then publish.')
    return redirect(reverse('events:org_meeting', args=[event.slug, meeting.number]) + '#draft')


@require_POST
@manager_required
@alerting
def meeting_generate(request, event, number):
    return _do_generate(request, event, _get_meeting(event, number))


@require_POST
@manager_required
@alerting
def meeting_publish(request, event, number):
    meeting = _get_meeting(event, number)
    action = request.POST.get('action', 'publish')
    if action == 'unpublish':
        meeting.status, meeting.proposal = Meeting.DRAFT, None
        meeting.save(update_fields=['status', 'proposal'])
        messages.info(request, f'{meeting.title} is hidden from players again.')
    elif action == 'complete':
        meeting.status = Meeting.COMPLETED
        meeting.save(update_fields=['status'])
        messages.success(request, f'{meeting.title} marked completed.')
    else:
        try:
            review.publish(meeting, request.POST.get('confirm', ''))
            messages.success(request, f'{meeting.title} published. Players can now see their matches.')
        except (ValueError, review.NeedsConfirmation) as exc:
            messages.error(request, str(exc))
            return redirect(reverse('events:org_meeting', args=[event.slug, meeting.number]) + '#publish')
    return redirect('events:org_meeting', slug=event.slug, number=meeting.number)


@require_POST
@manager_required
@alerting
def meeting_delete(request, event, number):
    meeting = _get_meeting(event, number)
    if meeting.matches.filter(status__in=Match.DONE_STATUSES).exists():
        messages.error(request, 'This meeting has recorded results and cannot be deleted.')
        return redirect('events:org_meeting', slug=event.slug, number=number)
    meeting.delete()
    messages.success(request, 'Meeting deleted.')
    return redirect('events:org_event', slug=event.slug)


# ------------------------------------------------------------------ matches

@manager_required
@alerting
def match_edit(request, event, match_id):
    match = get_object_or_404(Match, pk=match_id, event=event)
    if match.meeting is None:
        raise Http404
    if match.is_done and request.method == 'POST':
        messages.error(request, 'Completed matches cannot be moved or re-paired. Clear the result first.')
        return redirect('events:org_meeting', slug=event.slug, number=match.meeting.number)
    if match.status == Match.CANCELLED:
        messages.error(request, 'This match is cancelled. Restore it first.')
        return redirect('events:org_meeting', slug=event.slug, number=match.meeting.number)
    old, before = match.meeting, (match.slot_index, match.court, match.start_time)
    old_note, target = match.reschedule_note, match.meeting
    moving = request.GET.get('to') or request.POST.get('to')
    if moving:
        target = get_object_or_404(match_changes.move_targets(match), number=_int_or_none(moving))
    form = MatchEditForm(request.POST or None, instance=match, meeting=target, moving=bool(moving))
    back = _back(request, event, match.meeting)

    def page():
        return render(request, 'events/organize/match_form.html', {
            'event': event, 'form': form, 'match': Match.objects.get(pk=match_id), 'meeting': target,
            'moving': bool(moving), 'can_cancel': match.stage == Match.POOL, 'back': back,
            'swaps': [] if moving or match.is_done else match_changes.swap_candidates(match)})
    if request.method == 'POST' and form.is_valid():
        m = form.save(commit=False)
        slot, court, typed = m.slot_index, m.court, m.reschedule_note
        m.slot_index, m.court, m.start_time = before
        m.meeting = target
        scheduling.move_match(m, old, target, slot, court)
        if typed != old_note:
            m.reschedule_note = typed
        try:
            with scheduling.guard_published(target):
                m.save()
                snapshot_lineup(m)
                ScoreAudit.objects.create(match=m, user=request.user, action='moved' if moving else 'edited',
                                          old_value=f'{old.title} slot {before[0]} court {before[1]}'[:60],
                                          new_value=f'{target.title} slot {slot} court {court}'[:60])
        except scheduling.ScheduleConflict as exc:
            form.add_error(None, f'Not saved, because players can already see this schedule: {exc}.')
            return page()
        conflicts = [c for c in scheduling.meeting_conflicts(target) if m.pk in c['match_ids'] and c['hard']]
        if conflicts:
            messages.warning(request, 'Saved, but this creates a conflict: ' + '; '.join(
                f"{c['detail']} at {c['time']}" for c in conflicts))
        else:
            messages.success(request, f'Match moved to {target.title}.' if moving else 'Match updated.')
        if moving:
            messages.info(request, f'{old.title} now has one match fewer. Generating {old.title} again would replace it.')
            return redirect(reverse('events:org_meeting', args=[event.slug, target.number]) + '#draft')
        return redirect(back)
    return page()


@manager_required
@alerting
def match_move(request, event, match_id):
    match = get_object_or_404(Match.objects.select_related('meeting', 'event'), pk=match_id, event=event)
    try:
        match_changes.check_open(match)
    except match_changes.ChangeError as exc:
        messages.error(request, str(exc))
        return redirect('events:org_event', slug=event.slug)
    form = NewDateForm(request.POST or None, initial={'start_time': match.meeting.start_time})
    if request.method == 'POST' and form.is_valid():
        try:
            meeting = match_changes.move_to_new_date(match, user=request.user, **form.cleaned_data)
        except match_changes.ChangeError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f'Match moved to {meeting.title}.')
            return redirect(reverse('events:org_meeting', args=[event.slug, meeting.number]) + '#draft')
    return render(request, 'events/organize/match_move.html', {
        'event': event, 'match': match, 'form': form, 'targets': match_changes.move_targets(match)})


def _back(request, event, meeting):
    """Return to the court view when the edit started there, otherwise to the planner."""
    if (request.GET.get('from') or request.POST.get('from')) == 'courts':
        return reverse('events:org_courts', args=[event.slug]) + f'?meeting={meeting.number}'
    return reverse('events:org_meeting', args=[event.slug, meeting.number]) + '#draft'


@require_POST
@manager_required
@alerting
def match_swap(request, event, match_id):
    match = get_object_or_404(Match.objects.select_related('meeting'), pk=match_id, event=event)
    if match.meeting is None:
        raise Http404
    try:
        a, b = match_changes.swap(match, _int_or_none(request.POST.get('other')), request.user)
    except match_changes.ChangeError as exc:
        messages.error(request, str(exc))
        url = reverse('events:org_match_edit', args=[event.slug, match.pk])
        return redirect(url + ('?from=courts' if request.POST.get('from') == 'courts' else ''))
    messages.success(request, f'Swapped: {a} is now {fmt_time(a.start_time)} on court {a.court}; '
                               f'{b} is now {fmt_time(b.start_time)} on court {b.court}.')
    return redirect(_back(request, event, match.meeting))


@require_POST
@manager_required
@alerting
def match_cancel(request, event, match_id):
    match = get_object_or_404(Match, pk=match_id, event=event)
    try:
        if request.POST.get('action') == 'restore':
            kept = match_changes.restore(match, request.user)
            if kept:
                messages.success(request, 'Match restored.')
            else:
                messages.warning(request, 'Match restored, but its old time is taken. Give it a new time.')
        else:
            match_changes.cancel(match, request.user, request.POST.get('note', ''))
            messages.success(request, 'Match cancelled. Players see it as cancelled.' if match.meeting.is_published
                             else 'Match cancelled.')
    except match_changes.ChangeError as exc:
        messages.error(request, str(exc))
    if match.meeting is None:
        return redirect('events:org_event', slug=event.slug)
    return redirect(reverse('events:org_meeting', args=[event.slug, match.meeting.number]) + '#draft')


@manager_required
@alerting
def match_add(request, event, number):
    meeting = _get_meeting(event, number)
    division = get_object_or_404(Division, pk=request.GET.get('division') or request.POST.get('division'), event=event)
    match = Match(event=event, meeting=meeting, division=division)
    form = MatchEditForm(request.POST or None, instance=match, meeting=meeting, division=division)
    if request.method == 'POST' and form.is_valid():
        m = form.save(commit=False)
        m.start_time = meeting.slot_time(m.slot_index) if m.slot_index is not None else None
        try:
            with scheduling.guard_published(meeting):
                m.save()
                snapshot_lineup(m)
        except scheduling.ScheduleConflict as exc:
            form.add_error(None, f'Not added, because players can already see this schedule: {exc}.')
        else:
            messages.success(request, 'Match added.')
            return redirect(reverse('events:org_meeting', args=[event.slug, number]) + '#draft')
    return render(request, 'events/organize/match_form.html', {'event': event, 'form': form, 'match': match,
                                                                'meeting': meeting, 'adding': True,
                                                                'division': division})


@require_POST
@manager_required
@alerting
def match_delete(request, event, match_id):
    match = get_object_or_404(Match, pk=match_id, event=event)
    number = match.meeting.number if match.meeting else None
    if match.is_done:
        messages.error(request, 'Completed matches cannot be deleted.')
    else:
        match.delete()
        messages.success(request, 'Match removed from the draft.')
    if number:
        return redirect(reverse('events:org_meeting', args=[event.slug, number]) + '#draft')
    return redirect('events:org_event', slug=event.slug)


# ------------------------------------------------------------------ event day

@scorekeeper_required
def court_view(request, event):
    manage = can_manage(request.user, event)
    # Scorekeepers work from published weeks only; drafts belong to the director and co-admins.
    meetings = [m for m in event.meetings.order_by('number') if manage or m.is_published]
    number = _int_or_none(request.GET.get('meeting'))
    meeting = next((m for m in meetings if m.number == number), None)
    if meeting is None:
        meeting = focus_meeting([m for m in meetings if m.is_published] or meetings)
    grid = scheduling.meeting_grid(meeting) if meeting else None
    current = scheduling.current_round(meeting)[0] if meeting and meeting.date == today() else None
    return render(request, 'events/organize/courts.html', {
        'event': event, 'meetings': meetings, 'meeting': meeting, 'grid': grid, 'current': current,
        'score_form': ScoreForm(), 'manage': manage,
    })


@manager_required
def staff_view(request, event):
    can_change = can_change_staff(request.user, event)
    form = StaffForm(request.POST or None)
    if request.method == 'POST':
        if not can_change:
            raise PermissionDenied('Only the director can change staff.')
        if request.POST.get('remove'):
            EventRole.objects.filter(event=event, pk=request.POST['remove']).delete()
            messages.success(request, 'Role removed.')
            return redirect('events:org_staff', slug=event.slug)
        if form.is_valid():
            user = get_user_model().objects.filter(email__iexact=form.cleaned_data['email']).first()
            if not user:
                messages.error(request, 'No account uses that email. They need to sign up first.')
            else:
                EventRole.objects.get_or_create(event=event, user=user, role=form.cleaned_data['role'])
                messages.success(request, f'{user.email} is now a {dict(EventRole.ROLE_CHOICES)[form.cleaned_data["role"]].lower()}.')
            return redirect('events:org_staff', slug=event.slug)
    return render(request, 'events/organize/staff.html', {
        'event': event, 'form': form, 'can_change': can_change,
        'roles': event.roles.select_related('user', 'user__player')})


# ------------------------------------------------------------------ standings, ties, playoffs

@manager_required
@alerting
def playoffs_view(request, event, division_id):
    division = get_object_or_404(Division, pk=division_id, event=event)
    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'resolve':
                ids = [i for i in request.POST.get('order', '').split(',') if i.strip().isdigit()]
                if len(ids) < 2:
                    raise playoffs.PlayoffError('Put the tied teams in order.')
                playoffs.resolve_tie(division, ids)
                messages.success(request, 'Tie resolved by director decision.')
            elif action == 'clear_ties':
                division.tie_overrides = []
                division.save(update_fields=['tie_overrides'])
                messages.info(request, 'Director tie decisions cleared.')
            elif action == 'publish':
                playoffs.publish_seeds(division, request.POST.getlist('seed'))
                messages.success(request, 'Seeds published and the bracket is scheduled.')
            elif action == 'reset_bracket':
                playoffs.reset_bracket(division)
                messages.success(request, 'Bracket removed. Review the seeds and publish again.')
            elif action == 'reopen':
                playoffs.reopen(division)
                messages.success(request, f'{division.name} is open again.')
            elif action == 'finish':
                playoffs.finish_with_leaderboard(division)
                messages.success(request, f'{division.name} finished: {division.champion.name} wins on the leaderboard.')
        except playoffs.PlayoffError as exc:
            messages.error(request, str(exc))
        return redirect('events:org_playoffs', slug=event.slug, division_id=division.pk)
    state = playoffs.seeding_state(division)
    bracket = list(division.matches.filter(stage=Match.PLAYOFF).with_names()
                  .order_by('playoff_round', 'bracket_position'))
    from competition.playoffs import round_name
    for m in bracket:
        m.round_label = round_name(division.playoff_size, m.playoff_round)
    entries = {e.pk: e for e in division.entries.with_names()}
    tie_groups = []
    for r in state['rows']:
        if r.unresolved and list(r.tied_with) not in [g['ids'] for g in tie_groups]:
            tie_groups.append({'ids': list(r.tied_with), 'entries': [entries[i] for i in r.tied_with],
                               'rank': r.rank})
    return render(request, 'events/organize/playoffs.html', {
        'event': event, 'division': division, 'state': state, 'bracket': bracket, 'tie_groups': tie_groups,
        'rules': rules_for(event, division),
        'tie_expired': playoffs.has_expired_decision(division),
        'stale': playoffs.stale_reason(division), 'bracket_played': any(m.is_done for m in bracket),
    })
