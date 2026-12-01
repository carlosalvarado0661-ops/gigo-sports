from . import sports
from .models import Event, EventRole
from .permissions import is_organizer
from .services.partners import invites_for


def nav(request):
    user = request.user
    show_organize = False
    if user.is_authenticated:
        show_organize = (is_organizer(user) or Event.objects.filter(director=user).exists()
                         or EventRole.objects.filter(user=user).exists())
    return {'current_sport': sports.current(request), 'partner_invites': list(invites_for(user)),
            'show_organize': show_organize, 'app_name': 'GIGO Sports'}
