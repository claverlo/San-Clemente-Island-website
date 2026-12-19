from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("community", "0033_site_checkup"),
    ]

    operations = [
        migrations.AddField(
            model_name="chatmessage",
            name="edited_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
