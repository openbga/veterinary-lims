"""The first capability: Can review and release results (review_results, accounts.roles.CAPABILITIES),
for the independent review of results. Only the model's state changes: Django makes the permission
after migrating, as for every permission a model declares, and nobody holds it until it is granted
to an account or a group."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_single_sign_on"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="user",
            options={
                "permissions": [("review_results", "Can review and release results")],
                "verbose_name": "user",
                "verbose_name_plural": "users",
            },
        ),
    ]
