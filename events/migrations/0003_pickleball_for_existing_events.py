from django.db import migrations


def forwards(apps, schema_editor):
    Sport = apps.get_model('events', 'Sport')
    Event = apps.get_model('events', 'Event')
    sport, _ = Sport.objects.get_or_create(
        slug='pickleball', defaults={'name': 'Pickleball', 'tagline': 'Leagues, tournaments and scrambles',
                                     'icon': 'paddle'})
    Event.objects.filter(sport__isnull=True).update(sport=sport)


class Migration(migrations.Migration):

    dependencies = [('events', '0002_sport_and_partner_status')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
