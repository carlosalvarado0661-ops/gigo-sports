"""Public, spectator and player pages."""
import io

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from users import throttle
from users.views import safe_next

from . import areas, sports
from .forms import JoinForm, ScoreForm
from .models import Alert, ClubFollow, Division, Entry, Event, Match, Meeting, Sport
from .permissions import (can_keep_score, is_organizer, can_manage, can_submit_score, can_view, can_view_match, get_viewable_event,
                          grant_invite, roles_for)
from .services import alerts, cards, partners, players, playoffs, registration, scheduling, scoring
from .services.dates import focus_meeting, today
from .services.standings import division_standings, rules_for


def invite_url(request, event, division=None):
    url = request.build_absolute_uri(reverse('events:invite', args=[event.join_code]))
    if division:
        url += f'?d={division.pk}'
    return url


def home(request):
    """Opening page: pick a sport the first time, then go straight to it."""
    sport = sports.chosen(request)
    return redirect('events:sport_home', slug=sport.slug) if sport else sport_picker(request)


def sport_picker(request):
    live = Q(events__status=Event.STATUS_LIVE, events__visibility=Event.VIS_PUBLIC)
    return render(request, 'events/sports.html', {
        'sports': Sport.objects.filter(is_active=True).annotate(live_count=Count('events', filter=live))})


def sport_home(request, slug):
    sport = get_object_or_404(Sport, slug=slug, is_active=True)
    request.current_sport = sport
    area = areas.current(request)
    response = render(request, 'events/home.html', {
        'area': area,
        'live': players.live_events(request, sport, area),
        'open_groups': cards.by_date(cards.build(players.open_for_registration(sport, area), request.user)),
        'mine': players.my_events(request.user, sport) if request.user.is_authenticated else [],      # never filtered by area
    })
    return sports.remember(response, sport)


def public_events(request):
    sport = sports.current_or_only(request)
    if sport is None:
        return redirect('events:sports')
    area = areas.current(request)
    visible = area.filter(Event.objects.exclude(status=Event.STATUS_DRAFT).filter(visibility=Event.VIS_PUBLIC))
    if request.user.is_authenticated:      # the visitor's own events are listed wherever they are played
        mine = Event.objects.filter(
            Q(director=request.user) | Q(roles__user=request.user) |
            Q(divisions__entries__player1=request.user) | Q(divisions__entries__player2=request.user))
        visible = (visible | mine.exclude(status=Event.STATUS_DRAFT)).distinct()
    by_status = {s: [] for s in ('live', 'upcoming', 'completed')}
    for e in visible.filter(sport=sport).order_by('start_date', 'name').select_related('sport', 'host_club', 'city').prefetch_related(
            'meetings', Prefetch('divisions', queryset=Division.objects.with_spots())):
        past = e.has_ended and not e.is_live_now
        by_status['completed' if past else e.status].append(e)
    return render(request, 'events/public_events.html', {'area': area, **{
        s: cards.by_date(cards.build(events, request.user), newest_first=s == 'completed')
        for s, events in by_status.items()}})


def join_with_code(request):
    code = (request.GET.get('code') or '').strip().upper()
    if not code:
        return redirect('events:home')
    return redirect('events:invite', code=code)


def invite(request, code):
    """Invitation link / QR target. Grants view access to private events. Works whatever area is chosen."""
    if throttle.code_blocked(request):
        messages.error(request, 'Too many join codes were tried from this network. Please wait 15 minutes and try again.')
        return redirect('events:home')
    event = Event.objects.filter(join_code__iexact=code).first()
    if event is None or event.status == Event.STATUS_DRAFT:
        throttle.count_bad_code(request)
        messages.error(request, f'No event uses the join code “{code}”. Check the code and try again.')
        return redirect('events:home')
    grant_invite(request, event)
    division = request.GET.get('d')
    if event.is_registration_open:
        url = reverse('events:join', args=[event.slug])
        return sports.remember(redirect(f'{url}?d={division}' if division else url), event.sport)
    messages.info(request, 'Registration is closed for this event. You can still follow it here.')
    return sports.remember(redirect(event), event.sport)


def event_detail(request, slug):
    event = get_viewable_event(request, slug)
    divisions = list(event.divisions.with_spots())
    meetings = list(event.meetings.order_by('number'))
    if not can_manage(request.user, event):
        meetings = [m for m in meetings if m.is_published]
    live_meeting = focus_meeting([m for m in meetings if m.is_published])
    playing = live_meeting and event.status == Event.STATUS_LIVE and live_meeting.date == today()
    slot, current = scheduling.current_round(live_meeting) if playing else (None, [])
    my_entries = [e for e in players.user_entries(request.user) if e.division.event_id == event.pk]
    context = {
        'event': event, 'divisions': divisions, 'meetings': meetings,
        'open_divisions': [d for d in divisions if d.spots_remaining],
        'current': current, 'current_time': live_meeting.slot_time(slot) if slot is not None else None,
        'live_meeting': live_meeting,
        'my_entries': my_entries,
        'info': players.next_match_info(request.user, event) if my_entries else None,
        'can_manage': can_manage(request.user, event),
        'can_score': can_keep_score(request.user, event),
        'invite_url': invite_url(request, event),
        'champions': [d for d in divisions if d.champion_id],
        'rules': rules_for(event),
        'schedule_pending': not event.has_ended and not any(m.is_published for m in meetings),
    }
    return render(request, 'events/event_detail.html', context)


def event_schedule(request, slug, number=None):
    event = get_viewable_event(request, slug)
    manager = can_manage(request.user, event)
    meetings = list(event.meetings.order_by('number'))
    visible = meetings if manager else [m for m in meetings if m.is_published]
    if number is None:
        meeting = focus_meeting([m for m in visible if m.is_published] or visible)
    else:
        meeting = next((m for m in visible if m.number == number), None)
        if meeting is None:
            raise Http404
    grid = scheduling.meeting_grid(meeting) if meeting else None
    playoff_matches = list(event.matches.filter(stage=Match.PLAYOFF).with_names()
                          .order_by('division', 'playoff_round', 'bracket_position'))
    scorable = set()
    if request.user.is_authenticated and grid:
        roles = roles_for(request.user, event)
        for row in grid['rows']:
            for m in row['matches']:
                if can_submit_score(request.user, m, roles)[0] or (m.is_done and roles):
                    scorable.add(m.pk)
    return render(request, 'events/schedule.html', {
        'event': event, 'meetings': visible, 'meeting': meeting, 'grid': grid, 'scorable': scorable,
        'can_manage': manager, 'playoff_matches': playoff_matches,
        'byes': players.meeting_byes(request.user, meeting) if (meeting and request.user.is_authenticated
                                                                and players.user_matches(request.user, event).exists()) else [],
    })


def event_standings(request, slug):
    event = get_viewable_event(request, slug)
    divisions = list(event.divisions.select_related('champion__division', 'champion__player1__player',
                                                    'champion__player2__player'))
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
        for m in (division.matches.filter(stage=Match.PLAYOFF).with_names()
                 .order_by('playoff_round', 'bracket_position')):
            rounds.setdefault(m.playoff_round, []).append(m)
        from competition.playoffs import round_name
        bracket = [(round_name(division.playoff_size, r), ms) for r, ms in sorted(rounds.items())]
    return render(request, 'events/standings.html', {
        'event': event, 'divisions': divisions, 'division': division, 'rows': rows,
        'published': published, 'scope': scope, 'meeting': meeting, 'bracket': bracket,
        'rules': rules_for(event, division),
    })


@login_required
def join(request, slug):
    """One confirmation screen: division and partner only when needed."""
    event = get_object_or_404(Event, slug=slug)
    if not can_view(request, event):
        raise Http404
    request.current_sport = event.sport
    existing = [e for e in players.user_entries(request.user) if e.division.event_id == event.pk]
    divisions = list(Division.objects.filter(event=event).with_spots())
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
        messages.info(request, f'You’re already registered in {preselected.name}.')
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
                    team_name=form.cleaned_data['team_name'], confirmed=form.cleaned_data['confirm'])
            except registration.RegistrationError as exc:
                messages.error(request, str(exc))
            else:
                if created:
                    if entry.partner_status == Entry.PENDING:
                        messages.success(request, f"Your spot in {d.name} is held. {entry.partner_display} needs to "
                                                  f"accept in the app.")
                    else:
                        messages.success(request, f"You're in! {entry.name} — {d.name}.")
                else:
                    messages.info(request, f'You’re already registered in {d.name}.')
                return redirect('events:me', slug=event.slug)
    else:
        form = JoinForm(initial={'division': preselected}, divisions=queryset)
    return render(request, 'events/join.html', {
        'event': event, 'form': form, 'preselected': preselected, 'divisions': divisions,
        'existing': existing, 'available': [d for d in queryset if d.spots_remaining > 0],
        'rules': rules_for(event, preselected), 'rules_needed': any(d.eligibility_note for d in queryset),
    })


@login_required
def event_me(request, slug):
    event = get_viewable_event(request, slug)
    info = players.next_match_info(request.user, event)
    if info is None:
        messages.info(request, "You haven't joined this event yet.")
        return redirect(event)
    all_matches = sorted(players.user_matches(request.user, event, cancelled=True), key=players._sort_key)
    visible = [m for m in all_matches if m.meeting is None or m.meeting.is_published]
    hidden = [m for m in all_matches if m not in visible and m.status != Match.CANCELLED]
    byes = {}
    for m in visible:
        if m.meeting and m.status != Match.CANCELLED and m.meeting.pk not in byes:
            byes[m.meeting.pk] = (m.meeting, players.meeting_byes(request.user, m.meeting))
    return render(request, 'events/me.html', {
        'event': event, 'info': info, 'matches': visible, 'byes': list(byes.values()),
        'hidden_count': len(hidden),
        'invite_url': invite_url(request, event),
    })


@login_required
def my_events(request):
    """Every registration, wherever it is played: the area chosen for Discover never applies here."""
    follows = ClubFollow.objects.filter(user=request.user).select_related('club__city').order_by('-is_home', 'club__name')
    return render(request, 'events/my_events.html', {'mine': players.my_events(request.user), 'follows': follows})


@require_POST
@login_required
def partner_respond(request, entry_id):
    accept = request.POST.get('answer') == 'accept'
    try:
        entry = partners.respond(request.user, entry_id, accept, confirmed=request.POST.get('confirm') == 'on')
    except partners.PartnerError as exc:
        messages.error(request, str(exc))
        return redirect('events:my_events')
    if accept:
        messages.success(request, f"You're in! {entry.name} — {entry.division.name}.")
        return redirect('events:me', slug=entry.division.event.slug)
    messages.info(request, 'Partner request declined.')
    return redirect('events:my_events')


@require_POST
@login_required
def partner_change(request, entry_id):
    entry = get_object_or_404(Entry.objects.select_related('division__event'), pk=entry_id, player1=request.user)
    try:
        entry = partners.change_partner(request.user, entry_id, request.POST.get('partner', ''))
    except partners.PartnerError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'{entry.partner_display} needs to accept in the app.'
                         if entry.partner_status == Entry.PENDING else f'Your team is now {entry.name}.')
    return redirect('events:me', slug=entry.division.event.slug)


def event_qr(request, slug):
    event = get_viewable_event(request, slug)
    division = None
    if request.GET.get('d'):
        division = Division.objects.filter(event=event, pk=request.GET['d']).first()
    qr = segno.make(invite_url(request, event, division), error='m')
    svg = io.BytesIO()
    qr.save(svg, kind='svg', scale=6, dark='#0f1f3d', light='#ffffff')
    resp = HttpResponse(svg.getvalue(), content_type='image/svg+xml')
    resp['Cache-Control'] = 'private, max-age=300'
    return resp


def match_score(request, match_id):
    match = get_object_or_404(Match.objects.select_related('event', 'meeting', 'division', 'a1', 'a2', 'b1', 'b2'),
                              pk=match_id)
    if not can_view_match(request, match):
        raise Http404
    staff = can_keep_score(request.user, match.event)
    allowed, reason = can_submit_score(request.user, match)
    request.current_sport = match.event.sport
    nxt = safe_next(request) or match.event.get_absolute_url()
    if request.method == 'POST':
        if not allowed:
            raise PermissionDenied(reason)
        action = request.POST.get('action', 'score')
        try:
            with alerts.watch(match.event, request.user):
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
                if staff and match.stage == Match.POOL:
                    division = Division.objects.select_related('event').get(pk=match.division_id)
                    stale = playoffs.stale_reason(division)
                    if stale:
                        messages.warning(request, f'{division.name}: {stale} The director can fix this under Standings & playoffs.')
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
    if not can_view_match(request, match):
        raise Http404
    scoring.flag_dispute(match, request.user, request.POST.get('note', ''))
    messages.info(request, 'Dispute sent to the director. The current score stands until it is reviewed.')
    return redirect('events:match_score', match_id=match.pk)


@login_required
def alerts_view(request):
    """The signed-in person's own updates. Nobody else's can be listed or opened."""
    if request.method == 'POST':
        Alert.objects.filter(user=request.user, read_at=None).update(read_at=timezone.now())
        return redirect('events:alerts')
    items = list(Alert.objects.filter(user=request.user).select_related('event')[:50])
    return render(request, 'events/alerts.html', {'alerts': items, 'has_unread': any(not a.read_at for a in items)})


@login_required
def alert_open(request, pk):
    alert = get_object_or_404(Alert.objects.select_related('event'), pk=pk, user=request.user)
    if alert.read_at is None:
        Alert.objects.filter(pk=alert.pk).update(read_at=timezone.now())
    event = alert.event
    if event is None:          # an answer to an organizer request
        return redirect('events:org_dashboard' if is_organizer(request.user) else 'events:org_start')
    if any(e.division.event_id == event.pk for e in players.user_entries(request.user)):
        return redirect('events:me', slug=event.slug)
    return redirect(event)
