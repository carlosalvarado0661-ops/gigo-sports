import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('events', '0001_initial')]

    operations = [
        migrations.CreateModel(
            name='Sport',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=40, unique=True)),
                ('slug', models.SlugField(max_length=40, unique=True)),
                ('tagline', models.CharField(blank=True, max_length=80)),
                ('icon', models.CharField(choices=[('paddle', 'Paddle'), ('ball', 'Ball')], default='ball', max_length=20)),
                ('order', models.PositiveSmallIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True, help_text='Shown on the sport picker.')),
            ],
            options={'ordering': ['order', 'name']},
        ),
        migrations.AddField(
            model_name='event', name='sport',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='events',
                                    to='events.sport'),
        ),
        migrations.AddField(
            model_name='entry', name='partner_status',
            field=models.CharField(choices=[('confirmed', 'Confirmed'), ('pending', 'Waiting for partner to accept'),
                                            ('needed', 'Partner needed')], default='confirmed', max_length=10),
        ),
    ]
