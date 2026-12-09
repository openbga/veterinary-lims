"""The collection premises of an accession: the site of kind premises, of the submitting or the
owner organization, where its specimens were collected (accessions.services checks it; the
database's rule is migration 0021).

Reversing this migration drops the column. It is refused while any record of the accessions app
or any audit event of one exists, as every reverse of the app is (GUARD, the last operation, so
the first run on the way down): the app is never left part-way down.
"""

import django.db.models.deletion
from django.db import migrations, models

# Refuse the reverse while any record of the accessions app is kept, not only this migration's own.
# First hold every table of the app, in the order its writers take them (a writer under way
# finishes first, and none starts), then look. Plain SQL, self-contained.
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
        ("accessions", "0006_ordered_test_database_rules"),
        ("clients", "0003_site_premises_numbers"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="accession",
            name="collection_premises",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="collected_accessions",
                to="clients.clientsite",
                verbose_name="collection premises",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
