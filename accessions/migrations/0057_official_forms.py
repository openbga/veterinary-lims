"""Append-only administrative declarations and the form used for each official order.

The number is reserved after parallel accessions work. An old revision has no form key.
Earlier orders are untouched and the release path continues to read their original bytes.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

RULES = """
CREATE TRIGGER official_declaration_kept BEFORE UPDATE OR DELETE ON accessions_officialdeclaration
    FOR EACH ROW EXECUTE FUNCTION prevent_record_mutation();
CREATE TRIGGER official_order_kept BEFORE UPDATE OR DELETE ON accessions_officialorder
    FOR EACH ROW EXECUTE FUNCTION prevent_record_mutation();

CREATE FUNCTION accessions_official_declaration() RETURNS trigger AS $$
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Official forms require READ COMMITTED.' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM a.id FROM accessions_accession a JOIN accessions_subject s ON s.accession_id = a.id
        WHERE s.id = NEW.subject_id AND s.animal_id IS NOT NULL AND a.status <> 'cancelled'
        FOR UPDATE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A form belongs to an animal on an open accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM t.id FROM catalog_test t JOIN catalog_testrevision r ON r.id = t.current_revision_id
        WHERE t.id = NEW.test_id AND t.is_active AND r.id = NEW.test_revision_id
        AND r.content #> '{test,official_form}' IS NOT NULL FOR SHARE OF t;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'The form must use the current official test revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.previous_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM accessions_officialdeclaration d
        WHERE d.id = NEW.previous_id AND d.subject_id = NEW.subject_id AND d.test_id = NEW.test_id
          AND d.number = NEW.number - 1
    ) THEN
        RAISE EXCEPTION 'A correction follows the previous form for the same animal and test.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER official_declaration_check BEFORE INSERT ON accessions_officialdeclaration
    FOR EACH ROW EXECUTE FUNCTION accessions_official_declaration();

CREATE FUNCTION accessions_official_link() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM accessions_orderedtest o
        JOIN accessions_specimen s ON s.id = o.specimen_id
        JOIN accessions_officialdeclaration d ON d.subject_id = s.subject_id
            AND d.test_revision_id = o.test_revision_id AND d.test_id = o.test_id
        WHERE o.id = NEW.order_id AND d.id = NEW.declaration_id
            AND NOT EXISTS (SELECT 1 FROM accessions_officialdeclaration n WHERE n.previous_id = d.id)
    ) THEN
        RAISE EXCEPTION 'An order must use the latest form for its animal and test revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER official_link_check BEFORE INSERT ON accessions_officialorder
    FOR EACH ROW EXECUTE FUNCTION accessions_official_link();

-- A cancelled order can still appear on a report. Never move its serial to a different animal.
CREATE FUNCTION accessions_official_subject() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM accessions_officialorder issued
        JOIN accessions_orderedtest o ON o.id = issued.order_id
        WHERE o.specimen_id = OLD.id
    ) THEN
        RAISE EXCEPTION 'A specimen with an official order keeps its animal.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER official_subject_kept BEFORE UPDATE OF subject_id ON accessions_specimen
    FOR EACH ROW WHEN (OLD.subject_id IS DISTINCT FROM NEW.subject_id)
    EXECUTE FUNCTION accessions_official_subject();

-- Older writers did not run the checks of date and party corrections. Only a writer
-- checking this particular row and revision in the current transaction can change them.
CREATE FUNCTION accessions_official_correction() RETURNS trigger AS $$
DECLARE
    accession bigint;
BEGIN
    IF current_setting('openbga.official_correction', true) IS NOT DISTINCT FROM
        concat_ws('.', TG_TABLE_NAME, NEW.id, NEW.revision)
    THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'accessions_accession' THEN
        accession := NEW.id;
    ELSE
        accession := NEW.accession_id;
    END IF;
    IF EXISTS (SELECT 1 FROM accessions_officialdeclaration d
        JOIN accessions_subject s ON s.id = d.subject_id WHERE s.accession_id = accession)
    THEN
        RAISE EXCEPTION 'A correction must check the official paperwork.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER official_accession_correction BEFORE UPDATE ON accessions_accession
    FOR EACH ROW WHEN (
        (OLD.received_at, OLD.collected_on, OLD.veterinarian_id, OLD.owner_id, OLD.owner_name,
         OLD.client_reference, OLD.collection_premises_id, OLD.purpose)
        IS DISTINCT FROM
        (NEW.received_at, NEW.collected_on, NEW.veterinarian_id, NEW.owner_id, NEW.owner_name,
         NEW.client_reference, NEW.collection_premises_id, NEW.purpose)
    ) EXECUTE FUNCTION accessions_official_correction();
CREATE TRIGGER official_specimen_correction BEFORE UPDATE ON accessions_specimen
    FOR EACH ROW WHEN (OLD.collected_on IS DISTINCT FROM NEW.collected_on)
    EXECUTE FUNCTION accessions_official_correction();

CREATE FUNCTION accessions_official_current() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM catalog_test t JOIN catalog_testrevision r ON r.id = t.current_revision_id
        WHERE t.id = NEW.test_id AND r.id <> NEW.test_revision_id
            AND r.content #> '{test,official_form}' IS NOT NULL FOR SHARE OF t
    ) THEN
        RAISE EXCEPTION 'An order for an official test requires its current revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER official_current_check BEFORE INSERT ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION accessions_official_current();

CREATE FUNCTION accessions_official_required() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM catalog_testrevision
        WHERE id = NEW.test_revision_id AND content #> '{test,official_form}' IS NOT NULL
    ) AND NOT EXISTS (SELECT 1 FROM accessions_officialorder WHERE order_id = NEW.id)
    THEN
        RAISE EXCEPTION 'An official order needs its form.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER official_order_required AFTER INSERT ON accessions_orderedtest
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accessions_official_required();
"""

DROP = """
DROP TRIGGER official_accession_correction ON accessions_accession;
DROP TRIGGER official_specimen_correction ON accessions_specimen;
DROP FUNCTION accessions_official_correction();
DROP TRIGGER official_current_check ON accessions_orderedtest;
DROP FUNCTION accessions_official_current();
DROP TRIGGER official_subject_kept ON accessions_specimen;
DROP FUNCTION accessions_official_subject();
DROP TRIGGER official_order_required ON accessions_orderedtest;
DROP FUNCTION accessions_official_required();
DROP TRIGGER official_link_check ON accessions_officialorder;
DROP FUNCTION accessions_official_link();
DROP TRIGGER official_declaration_check ON accessions_officialdeclaration;
DROP FUNCTION accessions_official_declaration();
DROP TRIGGER official_order_kept ON accessions_officialorder;
DROP TRIGGER official_declaration_kept ON accessions_officialdeclaration;
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen,
        accessions_orderedtest, accessions_officialdeclaration, accessions_officialorder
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
        ("accessions", "0051_specimen_decided_at_index"),
        ("catalog", "0014_official_forms"),
        ("core", "0002_database_rules"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OfficialDeclaration",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveIntegerField()),
                ("serial", models.CharField(max_length=60)),
                ("drawn_on", models.DateField()),
                ("animal_identifier", models.CharField(blank=True, max_length=80)),
                ("description", models.CharField(blank=True, max_length=240)),
                ("markings", models.CharField(blank=True, max_length=240)),
                ("no_markings", models.BooleanField(default=False)),
                ("home_premises", models.CharField(blank=True, max_length=160)),
                ("accreditation", models.CharField(blank=True, max_length=60)),
                ("accession_facts", models.JSONField()),
                ("recorded_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reason", models.TextField(blank=True)),
                (
                    "previous",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="replacement",
                        to="accessions.officialdeclaration",
                    ),
                ),
                (
                    "recorded_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "subject",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="official_forms",
                        to="accessions.subject",
                    ),
                ),
                (
                    "test",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.test",
                    ),
                ),
                (
                    "test_revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.testrevision",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="OfficialOrder",
            fields=[
                (
                    "order",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        primary_key=True,
                        related_name="official_order",
                        serialize=False,
                        to="accessions.orderedtest",
                    ),
                ),
                (
                    "declaration",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="issued_orders",
                        to="accessions.officialdeclaration",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="officialdeclaration",
            constraint=models.UniqueConstraint(
                fields=("subject", "test", "number"), name="official_declaration_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="officialdeclaration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "serial__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="official_serial_given",
            ),
        ),
        migrations.AddConstraint(
            model_name="officialdeclaration",
            constraint=models.CheckConstraint(
                condition=models.Q(("no_markings", False), ("markings", ""), _connector="OR"),
                name="official_markings_one_way",
            ),
        ),
        migrations.AddConstraint(
            model_name="officialdeclaration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("number", 1), ("previous__isnull", True)),
                    models.Q(
                        ("number__gt", 1),
                        ("previous__isnull", False),
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="official_correction_with_reason",
            ),
        ),
        migrations.RunSQL(RULES, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
