from django.db import migrations, models

import events.models


def keep_rules_of_events_under_way(apps, schema_editor):
    """Events with results keep the exact rules they were played under. Others get the new defaults."""
    Event = apps.get_model('events', 'Event')
    Match = apps.get_model('events', 'Match')
    started = set(Match.objects.filter(status__in=['completed', 'forfeit']).values_list('event_id', flat=True))
    for e in Event.objects.all():
        points = e.ranking_basis == 'points'
        if e.pk in started:
            rules = {'tiebreakers': ['wins', 'diff', 'h2h_wins'] if points else ['h2h_wins', 'diff', 'scored']}
        elif points:
            rules = {'tiebreakers': ['record', 'diff', 'h2h']}
        else:
            rules = {'ranking_basis': 'record', 'tiebreakers': ['diff', 'h2h', 'scored']}
        Event.objects.filter(pk=e.pk).update(**rules)


def back(apps, schema_editor):
    apps.get_model('events', 'Event').objects.filter(ranking_basis='record').update(ranking_basis='wins')


class Migration(migrations.Migration):
    dependencies = [('events', '0008_match_cancel_note')]

    operations = [
        migrations.AddField(
            model_name='event', name='tiebreakers',
            field=models.JSONField(blank=True, default=events.models.default_tiebreakers)),
        migrations.AlterField(
            model_name='event', name='ranking_basis',
            field=models.CharField(choices=[('record', 'Win-loss record'), ('wins', 'Most wins'),
                                            ('points', 'Total points scored')], default='record', max_length=10)),
        migrations.RunPython(keep_rules_of_events_under_way, back),
    ]
