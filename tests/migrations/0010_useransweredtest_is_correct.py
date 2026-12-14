from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("tests", "0009_remove_test_explanation_and_is_premium"),
    ]

    operations = [
        migrations.AddField(
            model_name="useransweredtest",
            name="is_correct",
            field=models.BooleanField(blank=True, null=True, verbose_name="answered correctly"),
        ),
    ]
