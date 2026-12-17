import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

# Triggers are named after the existing accession, specimen and order guards, so their
# locks are held before membership is read. Invalidating the specimen and order revisions
# is part of appending a correction, including for a concurrent direct writer.
CREATE = """
CREATE FUNCTION accessions_pool_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Pool identity, membership and prior revisions are kept.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_pool_kept BEFORE UPDATE OR DELETE ON accessions_pool
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_kept();
CREATE TRIGGER accessions_poolrevision_kept BEFORE UPDATE OR DELETE ON accessions_poolrevision
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_kept();
CREATE TRIGGER accessions_poolmember_kept BEFORE UPDATE OR DELETE ON accessions_poolmember
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_kept();

CREATE FUNCTION accessions_pool_identity() RETURNS trigger AS $$
BEGIN
    PERFORM 1 FROM accessions_subject s JOIN accessions_accession a ON a.id = s.accession_id
    WHERE s.id = NEW.subject_id AND s.kind = 'pool' AND a.id = NEW.accession_id
        AND a.status IN ('received', 'in_progress', 'preliminary') FOR UPDATE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'An external pool needs its own subject of an accession without a final report.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_pool_identity BEFORE INSERT ON accessions_pool
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_identity();

CREATE FUNCTION accessions_pool_complete() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accessions_poolrevision WHERE pool_id = NEW.id) THEN
        RAISE EXCEPTION 'Record a pool subject with its identifier, specimen and members.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER accessions_pool_complete AFTER INSERT ON accessions_subject
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind = 'pool')
    EXECUTE FUNCTION accessions_pool_complete();

CREATE FUNCTION accessions_pool_specimen() RETURNS trigger AS $$
DECLARE
    is_pool boolean;
BEGIN
    SELECT kind = 'pool' INTO is_pool FROM accessions_subject WHERE id = NEW.subject_id;
    IF TG_OP = 'UPDATE' AND OLD.subject_id <> NEW.subject_id
        AND (is_pool OR EXISTS (SELECT 1 FROM accessions_pool WHERE subject_id = OLD.subject_id))
    THEN
        RAISE EXCEPTION 'A specimen cannot change to or from a pool.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF is_pool THEN
        IF NEW.parent_id IS NOT NULL OR NEW.decision NOT IN ('accepted', 'deviation')
            OR NOT EXISTS (SELECT 1 FROM accessions_pool WHERE subject_id = NEW.subject_id)
            OR EXISTS (SELECT 1 FROM accessions_specimen WHERE subject_id = NEW.subject_id
                AND id <> NEW.id)
            OR EXISTS (SELECT 1 FROM accessions_accession WHERE id = NEW.accession_id
                AND status NOT IN ('received', 'in_progress')
                AND NOT (TG_OP = 'INSERT' AND status = 'preliminary'))
        THEN
            RAISE EXCEPTION 'An external pool keeps one accepted specimen, fixed on release.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_OP = 'UPDATE' AND (
        OLD.subject_id <> NEW.subject_id OR OLD.specimen_type_id <> NEW.specimen_type_id
        OR OLD.kind <> NEW.kind OR NEW.decision IN ('pending', 'rejected')
    ) AND EXISTS (
        SELECT 1 FROM accessions_poolmember m
        JOIN accessions_poolrevision r ON r.id = m.revision_id
        WHERE m.specimen_id = OLD.id AND NOT EXISTS (
            SELECT 1 FROM accessions_poolrevision later
            WHERE later.pool_id = r.pool_id AND later.number > r.number
        )
    ) THEN
        RAISE EXCEPTION 'A current pool member keeps its subject, type, kind and eligibility.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_zpool_specimen BEFORE INSERT OR UPDATE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_specimen();

CREATE FUNCTION accessions_pool_allows(content jsonb, members integer)
RETURNS boolean AS $$
    SELECT COALESCE(
        jsonb_typeof(content #> '{test,pool_member_limit}') = 'number'
        AND (content #>> '{test,pool_member_limit}') ~ '^[0-9]+$'
        AND (content #>> '{test,pool_member_limit}')::numeric BETWEEN members AND 2147483647,
        false
    );
$$ LANGUAGE sql IMMUTABLE;

CREATE FUNCTION accessions_pool_order() RETURNS trigger AS $$
DECLARE
    subject bigint;
BEGIN
    SELECT p.subject_id INTO subject FROM accessions_specimen p
    JOIN accessions_pool h ON h.subject_id = p.subject_id
    WHERE p.id = NEW.specimen_id;
    IF FOUND THEN
        PERFORM 1 FROM catalog_test t JOIN catalog_testrevision r ON r.id = t.current_revision_id
        WHERE t.id = NEW.test_id AND t.is_active AND r.id = NEW.test_revision_id
          AND accessions_pool_allows(r.content, (
              SELECT member_count FROM accessions_poolrevision
              WHERE pool_id = subject ORDER BY number DESC LIMIT 1
          )) FOR SHARE OF t;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'The current test revision must allow this pool membership.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_zpool_order BEFORE INSERT ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_order();

CREATE FUNCTION accessions_pool_revision() RETURNS trigger AS $$
DECLARE
    target bigint;
    latest integer;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Pool records require READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- A new pool's first list may follow a preliminary report; a later list needs an unreleased
    -- accession, so a released membership stays as released.
    PERFORM 1 FROM accessions_accession a JOIN accessions_pool h ON h.accession_id = a.id
    WHERE h.subject_id = NEW.pool_id
        AND (a.status IN ('received', 'in_progress') OR (NEW.number = 1 AND a.status = 'preliminary'))
    FOR UPDATE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Only an open unreleased accession accepts a pool membership.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT id INTO target FROM accessions_specimen WHERE subject_id = NEW.pool_id FOR UPDATE;
    SELECT max(number) INTO latest FROM accessions_poolrevision WHERE pool_id = NEW.pool_id;
    IF target IS NULL OR NEW.number <> COALESCE(latest, 0) + 1 THEN
        RAISE EXCEPTION 'A pool needs a specimen and consecutive membership revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM 1 FROM accessions_orderedtest WHERE specimen_id = target ORDER BY id FOR UPDATE;
    IF EXISTS (
        SELECT 1 FROM accessions_orderedtest o JOIN catalog_testrevision r ON r.id = o.test_revision_id
        WHERE o.specimen_id = target AND o.status <> 'cancelled'
            AND (o.status <> 'ordered' OR NOT accessions_pool_allows(r.content, NEW.member_count))
    ) THEN
        RAISE EXCEPTION 'A membership must fit existing orders and cannot change after results.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number > 1 THEN
        -- Installation and reversal of the results app remain independent.
        IF to_regclass('results_result') IS NOT NULL THEN
            IF EXISTS (
                SELECT 1 FROM results_result v JOIN accessions_orderedtest o ON o.id = v.order_id
                WHERE o.specimen_id = target
            ) THEN
                RAISE EXCEPTION 'A pool membership cannot change after results.'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
        UPDATE accessions_specimen SET revision = revision + 1 WHERE id = target;
        UPDATE accessions_orderedtest SET revision = revision + 1
            WHERE specimen_id = target AND status <> 'cancelled';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_pool_revision BEFORE INSERT ON accessions_poolrevision
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_revision();

CREATE FUNCTION accessions_pool_member() RETURNS trigger AS $$
BEGIN
    PERFORM 1 FROM accessions_poolrevision r
    JOIN accessions_subject pool ON pool.id = r.pool_id
    JOIN accessions_subject s ON s.accession_id = pool.accession_id
    JOIN accessions_specimen p ON p.subject_id = s.id AND p.accession_id = s.accession_id
    WHERE r.id = NEW.revision_id AND NEW.position <= r.member_count
        AND s.id = NEW.subject_id AND s.kind = 'animal' AND s.species_id = pool.species_id
        AND p.id = NEW.specimen_id AND p.revision = NEW.specimen_revision
        AND (p.parent_id IS NOT NULL OR p.decision IN ('accepted','deviation'))
    FOR SHARE OF s, p;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A member must identify an eligible specimen and animal of this accession and species.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_pool_member BEFORE INSERT ON accessions_poolmember
    FOR EACH ROW EXECUTE FUNCTION accessions_pool_member();

CREATE FUNCTION accessions_pool_list_complete() RETURNS trigger AS $$
BEGIN
    IF NEW.member_count <> (
        SELECT count(*) FROM accessions_poolmember WHERE revision_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'Record the complete ordered membership in one transaction.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number > 1 AND
        (SELECT array_agg(m.specimen_id ORDER BY m.position) FROM accessions_poolmember m
            WHERE m.revision_id = NEW.id)
        = (SELECT array_agg(m.specimen_id ORDER BY m.position) FROM accessions_poolmember m
            JOIN accessions_poolrevision r ON r.id = m.revision_id
            WHERE r.pool_id = NEW.pool_id AND r.number = NEW.number - 1)
    THEN
        RAISE EXCEPTION 'A membership correction changes the list.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER accessions_pool_list_complete AFTER INSERT ON accessions_poolrevision
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accessions_pool_list_complete();
"""

DROP = """
DROP TRIGGER accessions_pool_list_complete ON accessions_poolrevision;
DROP FUNCTION accessions_pool_list_complete();
DROP TRIGGER accessions_pool_member ON accessions_poolmember;
DROP FUNCTION accessions_pool_member();
DROP TRIGGER accessions_pool_revision ON accessions_poolrevision;
DROP FUNCTION accessions_pool_revision();
DROP TRIGGER accessions_zpool_order ON accessions_orderedtest;
DROP FUNCTION accessions_pool_order();
DROP FUNCTION accessions_pool_allows(jsonb, integer);
DROP TRIGGER accessions_zpool_specimen ON accessions_specimen;
DROP FUNCTION accessions_pool_specimen();
DROP TRIGGER accessions_pool_complete ON accessions_subject;
DROP FUNCTION accessions_pool_complete();
DROP TRIGGER accessions_pool_identity ON accessions_pool;
DROP FUNCTION accessions_pool_identity();
DROP TRIGGER accessions_poolmember_kept ON accessions_poolmember;
DROP TRIGGER accessions_poolrevision_kept ON accessions_poolrevision;
DROP TRIGGER accessions_pool_kept ON accessions_pool;
DROP FUNCTION accessions_pool_kept();
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen,
        accessions_orderedtest, accessions_bulkreceipt, accessions_bulkrow,
        accessions_pool, accessions_poolrevision, accessions_poolmember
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
        ("accessions", "0053_many_animals"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Pool",
            fields=[
                (
                    "subject",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        primary_key=True,
                        related_name="pool",
                        serialize=False,
                        to="accessions.subject",
                    ),
                ),
                (
                    "reference",
                    models.CharField(max_length=60, verbose_name="External pool identifier"),
                ),
                ("reference_key", models.CharField(editable=False, max_length=240)),
            ],
        ),
        migrations.CreateModel(
            name="PoolMember",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("position", models.PositiveIntegerField()),
                ("specimen_revision", models.PositiveIntegerField()),
            ],
            options={
                "ordering": ["position"],
            },
        ),
        migrations.CreateModel(
            name="PoolRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveIntegerField()),
                ("member_count", models.PositiveIntegerField()),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                ("reason", models.TextField(blank=True)),
            ],
            options={
                "ordering": ["-number"],
            },
        ),
        migrations.RemoveConstraint(
            model_name="subject",
            name="accession_subject_kind_value",
        ),
        migrations.RemoveConstraint(
            model_name="subject",
            name="accession_subject_identity",
        ),
        migrations.RemoveConstraint(
            model_name="subject",
            name="accession_subject_sex_value",
        ),
        migrations.AlterField(
            model_name="subject",
            name="kind",
            field=models.CharField(
                choices=[("animal", "Animal"), ("group", "Group"), ("pool", "Pool")],
                default="animal",
                max_length=10,
            ),
        ),
        migrations.AddConstraint(
            model_name="subject",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["animal", "group", "pool"])),
                name="accession_subject_kind_value",
            ),
        ),
        migrations.AddConstraint(
            model_name="subject",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("animal__isnull", False),
                        ("group__isnull", True),
                        ("group_affected__isnull", True),
                        ("group_dead__isnull", True),
                        ("group_snapshot__isnull", True),
                        ("group_total__isnull", True),
                        ("kind", "animal"),
                    ),
                    models.Q(
                        ("age_days__isnull", True),
                        ("animal__isnull", True),
                        ("birth_date__isnull", True),
                        ("breed__isnull", True),
                        ("breed_text", ""),
                        ("estimated_age_value__isnull", True),
                        ("group__isnull", True),
                        ("group_affected__isnull", True),
                        ("group_dead__isnull", True),
                        ("group_snapshot__isnull", True),
                        ("group_total__isnull", True),
                        ("kind", "pool"),
                    ),
                    models.Q(
                        ("age_days__isnull", True),
                        ("animal__isnull", True),
                        ("birth_date__isnull", True),
                        ("breed__isnull", True),
                        ("breed_text", ""),
                        ("estimated_age_value__isnull", True),
                        ("group__isnull", False),
                        ("group_snapshot__isnull", False),
                        ("kind", "group"),
                    ),
                    _connector="OR",
                ),
                name="accession_subject_identity",
                violation_error_message="Choose an animal or a group for this subject.",
            ),
        ),
        migrations.AddConstraint(
            model_name="subject",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind__in", ["group", "pool"]), ("sex", "")),
                    models.Q(
                        ("kind", "animal"),
                        (
                            "sex__in",
                            ["male", "female", "male_castrated", "female_spayed", "unknown"],
                        ),
                    ),
                    _connector="OR",
                ),
                name="accession_subject_sex_value",
            ),
        ),
        migrations.AddField(
            model_name="pool",
            name="accession",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="pools",
                to="accessions.accession",
            ),
        ),
        migrations.AddField(
            model_name="poolmember",
            name="specimen",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="pool_memberships",
                to="accessions.specimen",
            ),
        ),
        migrations.AddField(
            model_name="poolmember",
            name="subject",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="pool_memberships",
                to="accessions.subject",
            ),
        ),
        migrations.AddField(
            model_name="poolrevision",
            name="created_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="poolrevision",
            name="pool",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="revisions",
                to="accessions.pool",
            ),
        ),
        migrations.AddField(
            model_name="poolmember",
            name="revision",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="members",
                to="accessions.poolrevision",
            ),
        ),
        migrations.AddConstraint(
            model_name="pool",
            constraint=models.UniqueConstraint(
                fields=("accession", "reference_key"),
                name="pool_reference_per_accession",
                violation_error_message="This pool identifier is already on the accession.",
            ),
        ),
        migrations.AddConstraint(
            model_name="pool",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("reference_key", ""), _negated=True),
                    models.Q(("reference__regex", "[[:cntrl:]]"), _negated=True),
                ),
                name="pool_reference_format",
                violation_error_message="Use up to 60 printable characters with at least one letter or digit.",
            ),
        ),
        migrations.AddConstraint(
            model_name="poolrevision",
            constraint=models.UniqueConstraint(
                fields=("pool", "number"), name="pool_revision_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="poolrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(("member_count__gte", 2)), name="pool_multiple_members"
            ),
        ),
        migrations.AddConstraint(
            model_name="poolrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("number", 1), ("reason", "")),
                    models.Q(
                        ("number__gt", 1),
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="pool_correction_reason",
            ),
        ),
        migrations.AddConstraint(
            model_name="poolmember",
            constraint=models.UniqueConstraint(
                fields=("revision", "position"), name="pool_position_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="poolmember",
            constraint=models.UniqueConstraint(
                fields=("revision", "subject"), name="pool_subject_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="poolmember",
            constraint=models.UniqueConstraint(
                fields=("revision", "specimen"), name="pool_specimen_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="poolmember",
            constraint=models.CheckConstraint(
                condition=models.Q(("position__gte", 1)), name="pool_position_positive"
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
