import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Every event now has a host club (0013 gave the existing ones Waco), so it becomes required."""

    dependencies = [
        ('events', '0013_pilot_club_waco'),
    ]

    operations = [
        migrations.AlterField(
            model_name='event',
            name='host_club',
            field=models.ForeignKey(help_text='The club running the event. It can play at another venue.',
                                    on_delete=django.db.models.deletion.PROTECT, related_name='events',
                                    to='events.club'),
        ),
    ]
