from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0015_rename_click_renewal_admin"),
    ]

    operations = [
        migrations.AddField(
            model_name="telegramuser",
            name="source",
            field=models.CharField(
                blank=True,
                help_text="Telegram /start source: yt, ig, or tt.",
                max_length=10,
                verbose_name="registration source",
            ),
        ),
    ]
