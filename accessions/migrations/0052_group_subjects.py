"""Keep group subjects and their own receipt-time facts alongside the original animal subjects.

The existing 0002 trigger retains identity, species, age basis and cancellation rules. The
additional checks hold the accession and the group while comparing the snapshot, and prevent
moving a group accession off the premises it recorded. A subsequent change of the group's
premises does not affect this accession. Animal rows and released copies need no rewrite.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F, Q

CREATE = """
CREATE FUNCTION accessions_group_facts() RETURNS trigger AS $$
DECLARE
    receipt record;
    source record;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.group_id IS DISTINCT FROM OLD.group_id
            OR NEW.group_snapshot IS DISTINCT FROM OLD.group_snapshot THEN
            RAISE EXCEPTION 'A subject keeps its group and the copy taken at receipt.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.kind <> 'group' THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'A group subject is checked only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT submitter_id, owner_id, collection_premises_id INTO receipt
    FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    SELECT g.client_id, g.premises_id, g.species_id,
        jsonb_build_object(
            'name', g.name, 'number', g.number, 'kind', g.kind,
            'production_class', g.production_class, 'species', species.common_name,
            'premises', jsonb_build_object(
                'name', site.name, 'premises_number', site.premises_number,
                'location_identifier', site.location_identifier, 'demonstration', site.premises_demo
            )
        ) AS copy INTO source
    FROM animals_animalgroup g
    JOIN animals_species species ON species.id = g.species_id
    JOIN clients_clientsite site ON site.id = g.premises_id
    WHERE g.id = NEW.group_id FOR SHARE OF site, species, g;
    IF NOT FOUND OR (
        source.client_id IS DISTINCT FROM receipt.submitter_id
        AND source.client_id IS DISTINCT FROM receipt.owner_id
    ) OR source.premises_id IS DISTINCT FROM receipt.collection_premises_id THEN
        RAISE EXCEPTION 'A group belongs to the submitting or owner organization at the collection premises.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.species_id IS DISTINCT FROM source.species_id
        OR NEW.group_snapshot IS DISTINCT FROM source.copy THEN
        RAISE EXCEPTION 'A group subject copies the group, premises and species at receipt.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_group_facts BEFORE INSERT OR UPDATE ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION accessions_group_facts();

-- 0021 keeps the named site in its organization and checks the owner when it changes.
CREATE FUNCTION accessions_group_premises() RETURNS trigger AS $$
BEGIN
    IF NEW.collection_premises_id IS DISTINCT FROM OLD.collection_premises_id THEN
        IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
            RAISE EXCEPTION 'Change collection premises at READ COMMITTED isolation.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM accessions_subject WHERE accession_id = OLD.id AND kind = 'group') THEN
            RAISE EXCEPTION 'An accession keeps the collection premises of its group.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_group_premises BEFORE UPDATE ON accessions_accession
    FOR EACH ROW EXECUTE FUNCTION accessions_group_premises();
"""
DROP = """
DROP TRIGGER accessions_group_premises ON accessions_accession;
DROP FUNCTION accessions_group_premises();
DROP TRIGGER accessions_group_facts ON accessions_subject;
DROP FUNCTION accessions_group_facts();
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


CHECKS = [
    models.UniqueConstraint(
        fields=["accession"],
        condition=Q(kind="group"),
        name="accession_one_group",
        violation_error_message="This accession already names a group.",
    ),
    models.CheckConstraint(
        condition=(
            Q(
                kind="animal",
                animal__isnull=False,
                group__isnull=True,
                group_snapshot__isnull=True,
                group_total__isnull=True,
                group_affected__isnull=True,
                group_dead__isnull=True,
            )
            | Q(
                kind="group",
                animal__isnull=True,
                group__isnull=False,
                group_snapshot__isnull=False,
                breed__isnull=True,
                breed_text="",
                birth_date__isnull=True,
                estimated_age_value__isnull=True,
                age_days__isnull=True,
            )
        ),
        name="accession_subject_identity",
        violation_error_message="Choose an animal or a group for this subject.",
    ),
    models.CheckConstraint(
        condition=Q(kind="group", sex="")
        | Q(
            kind="animal", sex__in=["male", "female", "male_castrated", "female_spayed", "unknown"]
        ),
        name="accession_subject_sex_value",
    ),
    models.CheckConstraint(
        condition=(
            # PostgreSQL's numeric NaN sorts above every finite value, even in numeric(19, 0).
            (
                Q(group_total__isnull=True)
                | Q(group_total__gt=0, group_total__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_affected__isnull=True)
                | Q(group_affected__gte=0, group_affected__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_dead__isnull=True)
                | Q(group_dead__gte=0, group_dead__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_total__isnull=True)
                | Q(group_affected__isnull=True)
                | Q(group_affected__lte=F("group_total"))
            )
            & (
                Q(group_total__isnull=True)
                | Q(group_dead__isnull=True)
                | Q(group_dead__lte=F("group_total"))
            )
        ),
        name="accession_group_counts",
        violation_error_message="Check the group size and each count against it.",
    ),
]


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0051_specimen_decided_at_index"),
        ("animals", "0006_animal_groups"),
    ]

    operations = [
        migrations.AddField(
            "subject",
            "group",
            models.ForeignKey(
                "animals.AnimalGroup",
                on_delete=django.db.models.deletion.PROTECT,
                null=True,
                blank=True,
                related_name="subjects",
            ),
        ),
        migrations.AddField(
            "subject",
            "group_snapshot",
            models.JSONField(null=True, blank=True, editable=False),
        ),
        *[
            migrations.AddField(
                "subject",
                field,
                models.DecimalField(label, max_digits=19, decimal_places=0, null=True, blank=True),
            )
            for field, label in (
                ("group_total", "Number in group"),
                ("group_affected", "Number affected"),
                ("group_dead", "Number dead"),
            )
        ],
        migrations.RemoveConstraint("subject", "accession_subject_kind_value"),
        migrations.RemoveConstraint("subject", "accession_subject_sex_value"),
        migrations.AlterField(
            "subject",
            "kind",
            models.CharField(
                max_length=10, choices=[("animal", "Animal"), ("group", "Group")], default="animal"
            ),
        ),
        migrations.AlterField(
            "subject",
            "sex",
            models.CharField(
                max_length=20,
                blank=True,
                choices=[
                    ("male", "Male"),
                    ("female", "Female"),
                    ("male_castrated", "Castrated male"),
                    ("female_spayed", "Spayed female"),
                    ("unknown", "Unknown"),
                ],
            ),
        ),
        migrations.AddConstraint(
            "subject",
            models.CheckConstraint(
                condition=Q(kind__in=["animal", "group"]),
                name="accession_subject_kind_value",
            ),
        ),
        *[migrations.AddConstraint("subject", check) for check in CHECKS],
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
