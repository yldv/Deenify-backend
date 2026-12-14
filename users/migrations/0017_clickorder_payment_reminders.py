from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0016_telegramuser_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="clickorder",
            name="payment_reminder_eligible",
            field=models.BooleanField(
                default=False,
                help_text="True only for orders created after payment reminders were enabled.",
                verbose_name="payment reminder eligible",
            ),
        ),
        migrations.AddField(
            model_name="clickorder",
            name="payment_reminder_sent_at",
            field=models.DateTimeField(
                blank=True, null=True, verbose_name="payment reminder sent at"
            ),
        ),
    ]
