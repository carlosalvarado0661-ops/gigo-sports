import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('events', '0003_pickleball_for_existing_events')]

    operations = [
        migrations.AlterField(
            model_name='event', name='sport',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events',
                                    to='events.sport'),
        ),
    ]
