import django.db.models.deletion
from django.db import migrations, models

from . import _run_rules


class Migration(migrations.Migration):
    dependencies = [
        ("holds", "0001_result_holds"),
        ("runs", "0001_runs_and_plate_layouts"),
    ]

    operations = [
        migrations.AddField(
            model_name="hold",
            name="run",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="runs.run",
            ),
        ),
        migrations.RemoveConstraint(model_name="hold", name="hold_one_scope"),
        migrations.AddConstraint(
            model_name="hold",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("accession__isnull", True),
                        ("order_count", 0),
                        ("run__isnull", True),
                        ("test__isnull", False),
                    ),
                    models.Q(
                        ("accession__isnull", False),
                        ("order_count__gt", 0),
                        ("run__isnull", True),
                        ("test__isnull", True),
                    ),
                    models.Q(
                        ("accession__isnull", True),
                        ("order_count", 0),
                        ("run__isnull", False),
                        ("test__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="hold_one_scope",
            ),
        ),
        migrations.RunSQL(_run_rules.CREATE, _run_rules.DROP),
    ]
