from .models import Event, EventRole
from .permissions import is_organizer


def nav(request):
    user = request.user
    show_organize = False
    if user.is_authenticated:
        show_organize = (is_organizer(user) or Event.objects.filter(director=user).exists()
                         or EventRole.objects.filter(user=user).exists())
    return {'show_organize': show_organize, 'app_name': 'Pickleball Events'}
