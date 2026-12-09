"""Keep a specimen and each of its derivatives on the same accession and animal.

The original order trigger accepts NULL decisions, which are now reserved for derivatives:
the shape constraint requires a decision on each received specimen. Every derived specimen
descends from an accepted received specimen and a parent with children must stay testable.
Orders thus retain their original constraints and foreign keys.
"""

import django.db.models.deletion
from django.db import migrations, models

# Use a new function so that reversing on an empty database restores the exact original trigger.
CREATE = """
CREATE FUNCTION accessions_specimen_lineage_rules() RETURNS trigger AS $$
DECLARE
    holder record;
    parent_row record;
    last_place integer;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Specimens are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.id IS DISTINCT FROM OLD.id
        OR NEW.accession_id IS DISTINCT FROM OLD.accession_id
        OR NEW.parent_id IS DISTINCT FROM OLD.parent_id
        OR NEW.sequence IS DISTINCT FROM OLD.sequence
        OR NEW.code IS DISTINCT FROM OLD.code
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
        OR NEW.is_demonstration IS DISTINCT FROM OLD.is_demonstration
    ) THEN
        RAISE EXCEPTION 'A specimen keeps its accession, parent, place, identifier, '
            'demonstration mark and who recorded it.' USING ERRCODE = 'check_violation';
    END IF;

    -- Serialize number allocation within an accession, including out-of-service inserts.
    IF TG_OP = 'INSERT' THEN
        SELECT number, status INTO holder FROM accessions_accession
        WHERE id = NEW.accession_id FOR UPDATE;
    ELSE
        SELECT number, status INTO holder FROM accessions_accession
        WHERE id = NEW.accession_id FOR SHARE;
    END IF;
    IF holder.status = 'cancelled' THEN
        RAISE EXCEPTION 'A cancelled accession takes no specimen, and its specimens are kept as '
            'they were.' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accessions_subject
        WHERE id = NEW.subject_id AND accession_id = NEW.accession_id
    ) THEN
        RAISE EXCEPTION 'A specimen is of one of its accession''s animals.'
            USING ERRCODE = 'check_violation';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF NEW.parent_id IS NOT NULL AND NEW.subject_id IS DISTINCT FROM OLD.subject_id THEN
            RAISE EXCEPTION 'A derived specimen stays with its parent''s animal.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF (NEW.subject_id IS DISTINCT FROM OLD.subject_id
            OR NEW.decision IN ('pending', 'rejected'))
            AND EXISTS (SELECT 1 FROM accessions_specimen WHERE parent_id = NEW.id)
        THEN
            RAISE EXCEPTION 'A specimen with derived specimens keeps its animal and must '
                'stay accepted.' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.parent_id IS NULL THEN
        IF NEW.code IS DISTINCT FROM holder.number || '-' || NEW.sequence::text THEN
            RAISE EXCEPTION 'A specimen identifier is its accession''s number, a hyphen and its '
                'place.' USING ERRCODE = 'check_violation';
        END IF;
        SELECT max(sequence) INTO last_place FROM accessions_specimen
        WHERE accession_id = NEW.accession_id AND parent_id IS NULL;
    ELSE
        -- The parent must already exist. Combined with an immutable parent link this excludes
        -- self-parenting and cycles even in bulk inserts with deferred foreign keys.
        SELECT accession_id, subject_id, parent_id, decision, code, is_demonstration INTO parent_row
        FROM accessions_specimen WHERE id = NEW.parent_id FOR SHARE;
        IF NOT FOUND OR parent_row.accession_id IS DISTINCT FROM NEW.accession_id
            OR parent_row.subject_id IS DISTINCT FROM NEW.subject_id THEN
            RAISE EXCEPTION 'A derived specimen belongs to its parent''s accession and animal.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.is_demonstration IS DISTINCT FROM parent_row.is_demonstration THEN
            RAISE EXCEPTION 'A derived specimen inherits its parent''s demonstration mark.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF parent_row.parent_id IS NULL AND parent_row.decision NOT IN ('accepted', 'deviation') THEN
            RAISE EXCEPTION 'Only an accepted specimen can have derived specimens.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.code IS DISTINCT FROM parent_row.code || '.' || NEW.sequence::text THEN
            RAISE EXCEPTION 'A derived specimen identifier is its parent''s identifier, a dot '
                'and its place.' USING ERRCODE = 'check_violation';
        END IF;
        SELECT max(sequence) INTO last_place FROM accessions_specimen WHERE parent_id = NEW.parent_id;
    END IF;
    IF NEW.sequence <= last_place THEN
        RAISE EXCEPTION 'A specimen takes a place after every place given among its siblings.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE TRIGGER accessions_specimen_rules
    BEFORE INSERT OR UPDATE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_lineage_rules();
"""
DROP = """
CREATE OR REPLACE TRIGGER accessions_specimen_rules
    BEFORE INSERT OR UPDATE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_rules();
DROP FUNCTION accessions_specimen_lineage_rules();
"""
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
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="specimen",
            name="specimen_accession_sequence",
        ),
        migrations.RemoveConstraint(
            model_name="specimen",
            name="specimen_coolant_state_value",
        ),
        migrations.AddField(
            model_name="specimen",
            name="is_demonstration",
            field=models.BooleanField(db_default=False, default=False, editable=False),
        ),
        migrations.AddField(
            model_name="specimen",
            name="kind",
            field=models.CharField(
                blank=True,
                choices=[
                    ("aliquot", "Aliquot"),
                    ("cassette", "Tissue cassette"),
                    ("block", "Tissue block"),
                    ("slide", "Slide"),
                    ("isolate", "Culture isolate"),
                    ("extract", "Nucleic acid extract"),
                ],
                db_default="",
                default="",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="specimen",
            name="made_on",
            field=models.DateField(blank=True, null=True, verbose_name="Date made"),
        ),
        migrations.AddField(
            model_name="specimen",
            name="parent",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="children",
                to="accessions.specimen",
            ),
        ),
        migrations.AlterField(
            model_name="specimen",
            name="containers",
            field=models.PositiveSmallIntegerField(
                blank=True,
                default=1,
                help_text="How many tubes, cups, jars or bags it came in.",
                null=True,
                verbose_name="Containers",
            ),
        ),
        migrations.AlterField(
            model_name="specimen",
            name="coolant_state",
            field=models.CharField(
                blank=True,
                choices=[
                    ("none", "No coolant (ambient)"),
                    ("cold", "Cold packs, still cold"),
                    ("warm", "Cold packs, warm"),
                    ("dry_ice", "Dry ice present"),
                    ("dry_ice_gone", "Dry ice gone"),
                ],
                max_length=20,
                verbose_name="Coolant on arrival",
            ),
        ),
        migrations.AlterField(
            model_name="specimen",
            name="decision",
            field=models.CharField(
                blank=True,
                choices=[
                    ("pending", "Not decided yet"),
                    ("accepted", "Accepted"),
                    ("deviation", "Accepted with a deviation"),
                    ("rejected", "Rejected"),
                ],
                default="pending",
                editable=False,
                max_length=20,
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="specimen",
            name="sequence",
            field=models.PositiveIntegerField(
                editable=False,
                help_text="The received specimen's place on the accession or the derived specimen's place under its parent, from 1.",
            ),
        ),
        migrations.AddConstraint(
            model_name="specimen",
            constraint=models.UniqueConstraint(
                condition=models.Q(("parent__isnull", True)),
                fields=("accession", "sequence"),
                name="specimen_accession_sequence",
                violation_error_message="This specimen identifier is already taken.",
            ),
        ),
        migrations.AddConstraint(
            model_name="specimen",
            constraint=models.UniqueConstraint(
                condition=models.Q(("parent__isnull", False)),
                fields=("parent", "sequence"),
                name="specimen_parent_sequence",
                violation_error_message="This derived specimen identifier is already taken.",
            ),
        ),
        migrations.AddConstraint(
            model_name="specimen",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("containers__isnull", False),
                        ("decision__isnull", False),
                        ("kind", ""),
                        ("made_on__isnull", True),
                        ("parent__isnull", True),
                    ),
                    models.Q(
                        ("collected_on__isnull", True),
                        ("container_problems", []),
                        ("containers__isnull", True),
                        ("coolant_state", ""),
                        ("decided_at__isnull", True),
                        ("decided_by__isnull", True),
                        ("decision__isnull", True),
                        (
                            "kind__in",
                            ["aliquot", "cassette", "block", "slide", "isolate", "extract"],
                        ),
                        ("made_on__isnull", False),
                        ("parent__isnull", False),
                        ("client_asked", False),
                        ("client_consulted", False),
                        ("deviation", ""),
                        ("report_statement", ""),
                        ("rejection_note", ""),
                        ("rejection_reason__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="specimen_received_or_derived",
                violation_error_message="Give receipt details for a received specimen or a kind and date made for a derived specimen.",
            ),
        ),
        migrations.AddConstraint(
            model_name="specimen",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("coolant_state__in", ["none", "cold", "warm", "dry_ice", "dry_ice_gone"]),
                    ("parent__isnull", False),
                    _connector="OR",
                ),
                name="specimen_coolant_state_value",
                violation_error_message="Choose the coolant as found from the list.",
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
