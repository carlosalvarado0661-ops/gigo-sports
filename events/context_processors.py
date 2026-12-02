from . import sports
from .models import Alert, Event, EventRole
from .permissions import is_organizer
from .services.partners import invites_for


def nav(request):
    user = request.user
    show_organize = False
    if user.is_authenticated:
        show_organize = (is_organizer(user) or Event.objects.filter(director=user).exists()
                         or EventRole.objects.filter(user=user).exists())
    invites = list(invites_for(user))
    updates = Alert.objects.filter(user=user, read_at=None).count() if user.is_authenticated else 0
    return {'current_sport': sports.current(request), 'partner_invites': invites, 'unread_alerts': updates,
            'my_badge': len(invites) + updates,
            'show_organize': show_organize, 'app_name': 'GIGO Sports'}
