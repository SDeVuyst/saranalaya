from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("events", "0019_events_rework_data")]

    operations = [
        migrations.AlterField(
            model_name='event',
            name='slug',
            field=models.SlugField(help_text='Used in the web address: vanakaam.be/events/<url-name>/', unique=True, verbose_name='URL name'),
        ),
    ]
