"""Event-scoped roles. Every view calls these; templates only mirror them."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Entry, Event, EventRole

SESSION_KEY = 'invited_events'


def is_organizer(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    player = getattr(user, 'player', None)
    return bool(player and player.is_organizer)


def roles_for(user, event):
    if not user.is_authenticated:
        return set()
    roles = set(EventRole.objects.filter(event=event, user=user).values_list('role', flat=True))
    if event.director_id == user.pk:
        roles.add('director')
    if user.is_superuser:
        roles.add('director')
    return roles


def can_manage(user, event):
    """Director or co-admin: roster, schedule, results, settings."""
    return bool(roles_for(user, event) & {'director', EventRole.COADMIN})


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


def can_submit_score(user, match):
    """Return (allowed, reason). Used for both the button and the POST."""
    event = match.event
    if not user.is_authenticated:
        return False, 'Sign in to enter scores.'
    if can_keep_score(user, event):
        return True, ''
    if not match.has_user(user):
        return False, 'Only staff and the players in this match can enter its score.'
    if not event.player_scoring:
        return False, 'The director has turned off player scoring for this event.'
    if match.meeting and not match.meeting.is_published:
        return False, 'This schedule is not published yet.'
    if match.is_done:
        return False, 'This score is already recorded. Ask the director or a scorekeeper to correct it.'
    return True, ''


def get_viewable_event(request, slug):
    event = get_object_or_404(Event, slug=slug)
    if not can_view(request, event):
        raise Http404('Event not found')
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
        return view(request, event, *args, **kwargs)
    return wrapper
