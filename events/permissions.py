"""Event-scoped roles. Every view calls these; templates only mirror them.

Who manages an event: its director, its co-admins, the host club's directors and
site admins. Scorekeepers keep score. Club organizers manage only the events they
direct or hold a role in. Players, followers and code holders only view.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Club, ClubRole, Entry, Event, EventRole, Match

SESSION_KEY = 'invited_events'


def is_organizer(user):
    """May create events: a site admin, or staff (director or organizer) of at least one club."""
    if not user.is_authenticated:
        return False
    return user.is_superuser or ClubRole.objects.filter(user=user, club__is_active=True).exists()


def organizer_clubs(user):
    """The clubs this person may create events for."""
    if not user.is_authenticated:
        return Club.objects.none()
    clubs = Club.objects.filter(is_active=True).select_related('city')
    return clubs if user.is_superuser else clubs.filter(staff__user=user).distinct()


def directed_clubs(user):
    """Clubs whose every event this person manages."""
    if not user.is_authenticated:
        return Club.objects.none()
    return Club.objects.filter(staff__user=user, staff__role=ClubRole.DIRECTOR)


def roles_for(user, event):
    """Roles on one event. A club director is director of every event the club hosts; a club
    organizer gets nothing here beyond the events they direct or hold an event role in.
    Following a club, holding a join code or playing never adds a role."""
    if not user.is_authenticated:
        return set()
    roles = set(EventRole.objects.filter(event=event, user=user).values_list('role', flat=True))
    if event.director_id == user.pk or user.is_superuser:
        roles.add('director')
    elif ClubRole.objects.filter(club_id=event.host_club_id, user=user, role=ClubRole.DIRECTOR).exists():
        roles.add('director')
    return roles


def can_manage(user, event):
    """Director or co-admin: roster, schedule, results, settings."""
    return bool(roles_for(user, event) & {'director', EventRole.COADMIN})


def can_change_staff(user, event):
    """Only the director, the host club's director, or a site admin decides who else has access."""
    return 'director' in roles_for(user, event)


def can_keep_score(user, event):
    return bool(roles_for(user, event) & {'director', EventRole.COADMIN, EventRole.SCOREKEEPER})


def is_participant(user, event):
    if not user.is_authenticated:
        return False
    return Entry.objects.filter(division__event=event).filter(
        player1=user).exists() or Entry.objects.filter(division__event=event, player2=user).exists()


def grant_invite(request, event):
    allowed = set(request.session.get(SESSION_KEY, []))
    allowed.add(event.pk)
    request.session[SESSION_KEY] = sorted(allowed)


def has_invite(request, event):
    return event.pk in request.session.get(SESSION_KEY, [])


def can_view(request, event):
    """Spectator-level access, including for direct links to private events."""
    user = request.user
    if can_keep_score(user, event):
        return True
    if event.status == Event.STATUS_DRAFT:
        return False
    if event.visibility == Event.VIS_PUBLIC:
        return True
    return has_invite(request, event) or is_participant(user, event)


def match_is_public(match):
    """False while the match belongs to a week the director has not published.
    Playoff matches become public when their seeds are published."""
    return match.stage == Match.PLAYOFF or match.meeting is None or match.meeting.is_published


def can_view_match(request, match):
    if not can_view(request, match.event):
        return False
    return match_is_public(match) or can_manage(request.user, match.event)


def can_staff_score(user, match, roles=None):
    """Managers may score any match; scorekeepers only published ones.
    Pass ``roles`` when asking about many matches of one event."""
    roles = roles_for(user, match.event) if roles is None else roles
    if roles & {'director', EventRole.COADMIN}:
        return True
    return EventRole.SCOREKEEPER in roles and match_is_public(match)


def can_submit_score(user, match, roles=None):
    """Return (allowed, reason). Used for both the button and the POST."""
    event = match.event
    if not user.is_authenticated:
        return False, 'Sign in to enter scores.'
    if match.status == Match.CANCELLED:
        return False, 'This match was cancelled.'
    if can_staff_score(user, match, roles):
        return True, ''
    if not match_is_public(match):
        return False, 'This schedule is not published yet.'
    if not match.has_user(user):
        return False, 'Only staff and the players in this match can enter its score.'
    if not event.player_scoring:
        return False, 'The director has turned off player scoring for this event.'
    if match.is_done:
        return False, 'This score is already recorded. Ask the director or a scorekeeper to correct it.'
    return True, ''


def get_viewable_event(request, slug):
    event = get_object_or_404(Event.objects.select_related('sport', 'host_club', 'city').prefetch_related('meetings'), slug=slug)
    if not can_view(request, event):
        raise Http404('Event not found')
    request.current_sport = event.sport
    return event


def manager_required(view):
    """Decorator for organizer views taking `slug`. 404s for anyone else so
    private events are not revealed."""
    @wraps(view)
    def wrapper(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        event = get_object_or_404(Event, slug=slug)
        if not can_manage(request.user, event):
            raise Http404('Event not found')
        request.current_sport = event.sport
        return view(request, event, *args, **kwargs)
    return wrapper


def scorekeeper_required(view):
    @wraps(view)
    def wrapper(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        event = get_object_or_404(Event, slug=slug)
        if not can_keep_score(request.user, event):
            raise Http404('Event not found')
        request.current_sport = event.sport
        return view(request, event, *args, **kwargs)
    return wrapper
