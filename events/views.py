"""Public, spectator and player pages."""
import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .forms import JoinForm, ScoreForm
from .models import Division, Event, Match, Meeting
from .permissions import (can_keep_score, can_manage, can_submit_score, can_view, get_viewable_event,
                          grant_invite)
from .services import players, registration, scheduling, scoring
from .services.standings import division_standings


def invite_url(request, event, division=None):
    url = request.build_absolute_uri(reverse('events:invite', args=[event.join_code]))
    if division:
        url += f'?d={division.pk}'
    return url


def home(request):
    context = {
        'live': players.live_events(request),
        'open_groups': players.open_for_registration(),
        'mine': players.my_events(request.user) if request.user.is_authenticated else [],
    }
    return render(request, 'events/home.html', context)


def public_events(request):
    visible = Event.objects.exclude(status=Event.STATUS_DRAFT).filter(visibility=Event.VIS_PUBLIC)
    if request.user.is_authenticated:
        mine = Event.objects.filter(
            Q(director=request.user) | Q(roles__user=request.user) |
            Q(divisions__entries__player1=request.user) | Q(divisions__entries__player2=request.user))
        visible = (visible | mine.exclude(status=Event.STATUS_DRAFT)).distinct()
    by_status = {s: [] for s in ('live', 'upcoming', 'completed')}
    for e in visible.order_by('start_date', 'name'):
        by_status.setdefault(e.status, []).append(e)
    return render(request, 'events/public_events.html', {'by_status': by_status})


def join_with_code(request):
    code = (request.GET.get('code') or '').strip().upper()
    if not code:
        return redirect('events:home')
    return redirect('events:invite', code=code)


def invite(request, code):
    """Invitation link / QR target. Grants view access to private events."""
    event = Event.objects.filter(join_code__iexact=code).first()
    if event is None or event.status == Event.STATUS_DRAFT:
        messages.error(request, f'No event uses the join code “{code}”. Check the code and try again.')
        return redirect('events:home')
    grant_invite(request, event)
    division = request.GET.get('d')
    if event.is_registration_open:
        url = reverse('events:join', args=[event.slug])
        return redirect(f'{url}?d={division}' if division else url)
    return redirect(event)


def event_detail(request, slug):
    event = get_viewable_event(request, slug)
    divisions = list(event.divisions.all())
    meetings = list(event.meetings.order_by('number'))
    if not can_manage(request.user, event):
        meetings = [m for m in meetings if m.is_published]
    live_meeting = next((m for m in reversed(meetings) if m.is_published), None)
    slot, current = scheduling.current_round(live_meeting) if (live_meeting and event.status == 'live') else (None, [])
    my_entries = [e for e in players.user_entries(request.user) if e.division.event_id == event.pk]
    context = {
        'event': event, 'divisions': divisions, 'meetings': meetings,
        'current': current, 'current_time': live_meeting.slot_time(slot) if slot is not None else None,
        'live_meeting': live_meeting,
        'my_entries': my_entries,
        'info': players.next_match_info(request.user, event) if my_entries else None,
        'can_manage': can_manage(request.user, event),
        'can_score': can_keep_score(request.user, event),
        'invite_url': invite_url(request, event),
        'champions': [d for d in divisions if d.champion_id],
    }
    return render(request, 'events/event_detail.html', context)


def event_schedule(request, slug, number=None):
    event = get_viewable_event(request, slug)
    manager = can_manage(request.user, event)
    meetings = list(event.meetings.order_by('number'))
    visible = meetings if manager else [m for m in meetings if m.is_published]
    if number is None:
        meeting = next((m for m in visible if m.status == Meeting.PUBLISHED), None) or (visible[-1] if visible else None)
    else:
        meeting = next((m for m in visible if m.number == number), None)
        if meeting is None:
            raise Http404
    grid = scheduling.meeting_grid(meeting) if meeting else None
    playoff_matches = list(event.matches.filter(stage=Match.PLAYOFF).select_related('a1', 'b1', 'division')
                           .prefetch_related('lineup').order_by('division', 'playoff_round', 'bracket_position'))
    scorable = set()
    if request.user.is_authenticated and grid:
        for row in grid['rows']:
            for m in row['matches']:
                if can_submit_score(request.user, m)[0] or (m.is_done and can_keep_score(request.user, event)):
                    scorable.add(m.pk)
    return render(request, 'events/schedule.html', {
        'event': event, 'meetings': visible, 'meeting': meeting, 'grid': grid, 'scorable': scorable,
        'can_manage': manager, 'playoff_matches': playoff_matches,
        'byes': players.meeting_byes(request.user, meeting) if (meeting and request.user.is_authenticated
                                                                and players.user_matches(request.user, event).exists()) else [],
    })


def event_standings(request, slug):
    event = get_viewable_event(request, slug)
    divisions = list(event.divisions.all())
    if not divisions:
        return render(request, 'events/standings.html', {'event': event, 'divisions': []})
    try:
        division = next(d for d in divisions if str(d.pk) == request.GET.get('division'))
    except StopIteration:
        division = divisions[0]
    published = [m for m in event.meetings.order_by('number') if m.is_published]
    scope = request.GET.get('scope', 'season')
    meeting = next((m for m in published if str(m.number) == scope), None)
    rows = division_standings(division, meeting=meeting)
    bracket = []
    if division.seeds_published:
        rounds = {}
        for m in (division.matches.filter(stage=Match.PLAYOFF).select_related('a1', 'b1')
                  .prefetch_related('lineup').order_by('playoff_round', 'bracket_position')):
            rounds.setdefault(m.playoff_round, []).append(m)
        from competition.playoffs import round_name
        bracket = [(round_name(division.playoff_size, r), ms) for r, ms in sorted(rounds.items())]
    return render(request, 'events/standings.html', {
        'event': event, 'divisions': divisions, 'division': division, 'rows': rows,
        'published': published, 'scope': scope, 'meeting': meeting, 'bracket': bracket,
        'basis': event.get_ranking_basis_display(),
    })


@login_required
def join(request, slug):
    """One confirmation screen: division and partner only when needed."""
    event = get_object_or_404(Event, slug=slug)
    if not can_view(request, event):
        raise Http404
    existing = [e for e in players.user_entries(request.user) if e.division.event_id == event.pk]
    divisions = Division.objects.filter(event=event)
    open_divs = [d for d in divisions if d.spots_remaining > 0]
    if not event.is_registration_open:
        messages.info(request, 'Registration is closed for this event. You can still follow it here.')
        return redirect(event)

    preselected = None
    d_param = request.GET.get('d') or request.POST.get('division')
    if d_param:
        preselected = next((d for d in divisions if str(d.pk) == str(d_param)), None)
    already = {e.division_id: e for e in existing}
    if preselected and preselected.pk in already:
        messages.info(request, f'You are already registered in {preselected.name}.')
        return redirect('events:me', slug=event.slug)
    if preselected and request.method == 'GET' and preselected.spots_remaining == 0:
        messages.warning(request, f'{preselected.name} is full. Choose another division below.')
        preselected = None
    if preselected is None and not request.GET.get('all'):
        choosable = [d for d in open_divs if d.pk not in already]
        if len(choosable) == 1:
            preselected = choosable[0]
    queryset = Division.objects.filter(pk__in=[d.pk for d in divisions if d.pk not in already])

    if request.method == 'POST':
        form = JoinForm(request.POST, divisions=queryset)
        if form.is_valid():
            d = form.cleaned_data['division']
            try:
                entry, created = registration.register(
                    request.user, d, partner=form.cleaned_data['partner'],
                    team_name=form.cleaned_data['team_name'])
            except registration.RegistrationError as exc:
                messages.error(request, str(exc))
            else:
                if created:
                    messages.success(request, f"You're in! {entry.name} — {d.name}.")
                else:
                    messages.info(request, f'You were already registered in {d.name}.')
                return redirect('events:me', slug=event.slug)
    else:
        form = JoinForm(initial={'division': preselected}, divisions=queryset)
    return render(request, 'events/join.html', {
        'event': event, 'form': form, 'preselected': preselected, 'divisions': divisions,
        'existing': existing, 'available': [d for d in queryset if d.spots_remaining > 0],
    })


@login_required
def event_me(request, slug):
    event = get_viewable_event(request, slug)
    info = players.next_match_info(request.user, event)
    if info is None:
        messages.info(request, "You haven't joined this event yet.")
        return redirect(event)
    all_matches = sorted(players.user_matches(request.user, event), key=players._sort_key)
    visible = [m for m in all_matches if m.meeting is None or m.meeting.is_published]
    byes = {}
    for m in visible:
        if m.meeting and m.meeting.pk not in byes:
            byes[m.meeting.pk] = (m.meeting, players.meeting_byes(request.user, m.meeting))
    return render(request, 'events/me.html', {
        'event': event, 'info': info, 'matches': visible, 'byes': list(byes.values()),
        'hidden_count': len(all_matches) - len(visible),
        'invite_url': invite_url(request, event),
    })


@login_required
def my_events(request):
    return render(request, 'events/my_events.html', {'mine': players.my_events(request.user)})


def event_qr(request, slug):
    event = get_viewable_event(request, slug)
    division = None
    if request.GET.get('d'):
        division = Division.objects.filter(event=event, pk=request.GET['d']).first()
    qr = segno.make(invite_url(request, event, division), error='m')
    resp = HttpResponse(qr.svg_inline(scale=6, dark='#12312b', light='#ffffff'), content_type='image/svg+xml')
    resp['Cache-Control'] = 'private, max-age=300'
    return resp


def match_score(request, match_id):
    match = get_object_or_404(Match.objects.select_related('event', 'meeting', 'division', 'a1', 'a2', 'b1', 'b2'),
                              pk=match_id)
    if not can_view(request, match.event):
        raise Http404
    staff = can_keep_score(request.user, match.event)
    allowed, reason = can_submit_score(request.user, match)
    nxt = request.POST.get('next') or request.GET.get('next') or match.event.get_absolute_url()
    if not nxt.startswith('/'):
        nxt = match.event.get_absolute_url()
    if request.method == 'POST':
        if not allowed:
            raise PermissionDenied(reason)
        action = request.POST.get('action', 'score')
        try:
            if action == 'forfeit':
                scoring.record_forfeit(match, request.user, request.POST.get('winner'), request.POST.get('note', ''))
                messages.success(request, 'Forfeit recorded.')
            elif action == 'clear':
                scoring.clear_result(match, request.user)
                messages.success(request, 'Result cleared.')
            else:
                form = ScoreForm(request.POST)
                if not form.is_valid():
                    raise scoring.ScoreError('Enter both scores (0–99).')
                scoring.record_score(match, request.user, form.cleaned_data['score_a'], form.cleaned_data['score_b'])
                messages.success(request, f'Score saved: {match.side_label("A")} {match.score_a} – '
                                          f'{match.score_b} {match.side_label("B")}.')
            return redirect(nxt)
        except scoring.ScoreError as exc:
            messages.error(request, str(exc))
    form = ScoreForm(initial={'score_a': match.score_a, 'score_b': match.score_b})
    return render(request, 'events/match_score.html', {
        'match': match, 'form': form, 'allowed': allowed, 'reason': reason, 'staff': staff, 'next': nxt,
        'audits': match.audits.select_related('user')[:10] if staff else [],
        'can_dispute': match.is_done and (match.has_user(request.user) or staff) and not match.disputed,
    })


@require_POST
@login_required
def match_dispute(request, match_id):
    match = get_object_or_404(Match, pk=match_id)
    if not can_view(request, match.event):
        raise Http404
    scoring.flag_dispute(match, request.user, request.POST.get('note', ''))
    messages.info(request, 'Dispute sent to the director. The current score stands until it is reviewed.')
    return redirect('events:match_score', match_id=match.pk)
