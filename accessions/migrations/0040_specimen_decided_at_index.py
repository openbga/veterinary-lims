"""An index on specimens' decision times, from which the Laboratory supervisor dashboard counts
receipt outcomes by month (accessions.dashboard.outcomes). Only an index: no row changes, and its
reverse drops nothing but the index."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accessions", "0032_order_panel_rules")]

    operations = [
        migrations.AddIndex(
            model_name="specimen",
            index=models.Index(
                condition=models.Q(("decided_at__isnull", False)),
                fields=["decided_at"],
                name="specimen_decided_at",
            ),
        ),
    ]
