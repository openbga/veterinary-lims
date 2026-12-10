"""An order keeps the panel it came from: the panel's revision current when it was ordered
(catalog.PanelRevision), or none for a test ordered on its own. Existing orders name none.

Reversing it is refused while any order names a panel revision (GUARD, the last operation, so on
the reverse it runs first): that is what the reverse would lose. Other accessions records do not
stand in its way, so the catalog's own migrations can still be unapplied as before (each with its
own guard) while no order came from a panel. The check locks the order table first.
"""

import django.db.models.deletion
from django.db import migrations, models

GUARD = """
DO $$
BEGIN
    -- Wait for any transaction writing orders, then look at what it committed: the migration's
    -- transaction keeps the lock, so no order from a panel is written before the column or its
    -- rule goes.
    LOCK TABLE accessions_orderedtest IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_orderedtest WHERE panel_revision_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Orders placed from a panel exist: this migration is not reversed while '
            'they are kept, since each would lose the panel it came from. Nothing of the '
            'accessions app was changed; a migration of another app unapplied before this '
            'refusal is applied again by running "manage.py migrate".'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0030_derived_specimens"),
        ("catalog", "0008_panel_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderedtest",
            name="panel_revision",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.panelrevision",
                verbose_name="panel ordered",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
