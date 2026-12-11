"""An order keeps the panel it came from: the panel's revision current when it was ordered
(catalog.PanelRevision), or none for a test ordered on its own. Existing orders name none.

Reversing it is refused while any accessions record or its history exists (GUARD, the app's
check, as for 0030: the last operation, so on the reverse it runs first), so a way down never
leaves the accessions app part-applied. An empty database reverses cleanly.
"""

import django.db.models.deletion
from django.db import migrations, models

GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen,
        accessions_orderedtest
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_accession)
        OR EXISTS (SELECT 1 FROM accessions_subject)
        OR EXISTS (SELECT 1 FROM accessions_accessionsettings)
        OR EXISTS (SELECT 1 FROM accessions_accessioncounter)
        OR EXISTS (SELECT 1 FROM accessions_rejectionreason)
        OR EXISTS (SELECT 1 FROM accessions_specimen)
        OR EXISTS (SELECT 1 FROM accessions_orderedtest)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'accessions.%')
    THEN
        RAISE EXCEPTION 'Accession records or their history exist (accessions, their animals, '
            'specimens, ordered tests, rejection reasons, the numbering settings or counter): '
            'this migration is not reversed while they are kept. Nothing of the accessions app '
            'was changed; a migration of another app unapplied before this refusal is applied '
            'again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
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
