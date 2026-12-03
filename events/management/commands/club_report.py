"""Clubs, their staff, and every event's host club and venue city.

    python manage.py club_report
    python manage.py club_report --set-city riverside-tuesday-league waco-tx

Events whose venue city is blank are marked REVIEW: they are listed only under
"All public events" until a city is set here or on the event's settings page.
"""
from django.core.management.base import BaseCommand, CommandError

from events.models import City, Club, ClubRole, Event
from users.models import display_name_for


class Command(BaseCommand):
    help = 'List clubs, staff and venue cities; optionally set one event’s venue city.'

    def add_arguments(self, parser):
        parser.add_argument('--set-city', nargs=2, metavar=('EVENT_SLUG', 'CITY_SLUG'))

    def handle(self, *args, set_city=None, **opts):
        if set_city:
            event = Event.objects.filter(slug=set_city[0]).first()
            city = City.objects.filter(slug=set_city[1]).first()
            if event is None or city is None:
                raise CommandError('Unknown event or city slug.')
            Event.objects.filter(pk=event.pk).update(city=city)      # nothing else on the event changes
            self.stdout.write(self.style.SUCCESS(f'{event.name}: venue city is now {city.label}.'))
            return
        self.stdout.write('Cities: ' + ', '.join(f'{c.label} ({c.slug})' for c in City.objects.all()))
        for club in Club.objects.select_related('city'):
            self.stdout.write(f'\n{club.name}  [{club.slug}]  {club.city.label}  {club.address}')
            for r in ClubRole.objects.filter(club=club).select_related('user__player').order_by('role'):
                self.stdout.write(f'    {r.get_role_display()}: {display_name_for(r.user)}')
        self.stdout.write('\nEvents (host club | venue | address | venue city):')
        for e in Event.objects.select_related('host_club', 'city').order_by('pk'):
            city = e.city.label if e.city else 'REVIEW: no venue city'
            self.stdout.write(f'  {e.slug:32} {e.host_club.name[:22]:22} | {e.venue[:30]:30} | {(e.address or "-")[:34]:34} | '
                              f'{city}  [{e.visibility}]')
