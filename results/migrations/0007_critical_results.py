"""Keep the exact comparison and an append-only accession call log."""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import results.models

CREATE = """
ALTER FUNCTION results_revision_records(results_result, results_resultrevision)
    RENAME TO results_revision_records_before_critical;
CREATE FUNCTION results_revision_records(r results_result, v results_resultrevision)
RETURNS boolean AS $$
    SELECT results_revision_records_before_critical(r, v)
        AND v.critical_low::text IS NOT DISTINCT FROM r.critical_low::text
        AND v.critical_high::text IS NOT DISTINCT FROM r.critical_high::text
        AND v.critical_flag IS NOT DISTINCT FROM r.critical_flag
$$ LANGUAGE sql STABLE;

-- Existing rules check the interval identity, revision, demo mark and unit. A
-- qualified number must establish the crossing for every value it permits.
CREATE FUNCTION results_critical_comparison() RETURNS trigger AS $$
DECLARE
    lo numeric;
    hi numeric;
    expected text := '';
BEGIN
    IF NEW.interval_id IS NOT NULL THEN
        SELECT critical_low, critical_high INTO lo, hi
        FROM catalog_referenceinterval WHERE id = NEW.interval_id;
    END IF;
    IF NEW.judgement = 'judged' THEN
        IF (NEW.qualifier = '' AND NEW.value_decimal < lo)
            OR (NEW.qualifier = '<' AND NEW.value_decimal <= lo)
        THEN
            expected := 'low';
        ELSIF (NEW.qualifier = '' AND NEW.value_decimal > hi)
            OR (NEW.qualifier = '>' AND NEW.value_decimal >= hi)
        THEN
            expected := 'high';
        END IF;
    END IF;
    IF NEW.critical_low::text IS DISTINCT FROM lo::text
        OR NEW.critical_high::text IS DISTINCT FROM hi::text
        OR NEW.critical_flag IS DISTINCT FROM expected
    THEN
        RAISE EXCEPTION 'Keep the exact critical limits and direction of the comparison.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_result_valid_critical_comparison
    BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW EXECUTE FUNCTION results_critical_comparison();

CREATE FUNCTION results_call_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Calls and their result revisions are kept as recorded.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_call_is_kept BEFORE UPDATE OR DELETE ON results_resultcall
    FOR EACH ROW EXECUTE FUNCTION results_call_is_kept();
CREATE TRIGGER results_callline_is_kept BEFORE UPDATE OR DELETE ON results_callline
    FOR EACH ROW EXECUTE FUNCTION results_call_is_kept();

CREATE FUNCTION results_call_check() RETURNS trigger AS $$
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION 'Record a call at READ COMMITTED isolation.'
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    PERFORM 1 FROM accessions_accession
        WHERE id = NEW.accession_id AND status <> 'cancelled' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A call belongs to an accession that has not been cancelled.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.replaces_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM results_resultcall previous WHERE previous.id = NEW.replaces_id
        AND previous.accession_id = NEW.accession_id AND previous.caller_id = NEW.caller_id
        AND previous.line_count > 0 AND previous.recorded_at <= NEW.recorded_at
    ) THEN
        RAISE EXCEPTION 'A correction keeps the accession and caller of a previous call.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_call_check BEFORE INSERT ON results_resultcall
    FOR EACH ROW EXECUTE FUNCTION results_call_check();

CREATE FUNCTION results_callline_check() RETURNS trigger AS $$
DECLARE
    c results_resultcall%ROWTYPE;
    line bigint;
BEGIN
    SELECT * INTO c FROM results_resultcall WHERE id = NEW.call_id;
    IF NOT FOUND OR (SELECT count(*) FROM results_callline WHERE call_id = c.id) >= c.line_count
    THEN
        RAISE EXCEPTION 'Cannot add results to a recorded call.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- The form records the minute. A line names the current revision, a revision
    -- already given on the call this one corrects, or a critical revision whose
    -- correction was saved after the call time. Nothing else that is obsolete.
    SELECT r.id INTO line
    FROM results_resultrevision v JOIN results_result r ON r.id = v.result_id
    JOIN accessions_orderedtest o ON o.id = r.order_id
    WHERE v.id = NEW.revision_id AND v.not_done_reason = ''
        AND o.accession_id = c.accession_id AND o.status <> 'cancelled'
        AND date_trunc('minute', v.changed_at AT TIME ZONE 'UTC') <= (c.called_at AT TIME ZONE 'UTC')
        AND (v.number = r.revision OR EXISTS (
            SELECT 1 FROM results_callline original
            WHERE original.call_id = c.replaces_id AND original.revision_id = v.id
        ) OR (v.critical_flag <> '' AND EXISTS (
            SELECT 1 FROM results_resultrevision correction
            WHERE correction.result_id = v.result_id AND correction.number = v.number + 1
                AND correction.changed_at > c.called_at
        )))
    FOR SHARE OF r;
    IF NOT FOUND OR EXISTS (
        SELECT 1 FROM results_callline prior
        JOIN results_resultrevision v ON v.id = prior.revision_id
        WHERE prior.call_id = c.id AND v.result_id = line
    ) THEN
        RAISE EXCEPTION 'A call names a saved result of its accession once, at the revision given.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_callline_check BEFORE INSERT ON results_callline
    FOR EACH ROW EXECUTE FUNCTION results_callline_check();

CREATE FUNCTION results_call_complete() RETURNS trigger AS $$
BEGIN
    IF NEW.line_count <> (SELECT count(*) FROM results_callline WHERE call_id = NEW.id) THEN
        RAISE EXCEPTION 'Record all selected result revisions in the call transaction.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_call_complete AFTER INSERT ON results_resultcall
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION results_call_complete();
"""

DROP = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision, results_resultcall, results_callline,
        core_auditevent IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_resultcall)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type = 'results.resultcall')
        OR EXISTS (
            SELECT 1 FROM results_resultrevision
            WHERE critical_low IS NOT NULL OR critical_high IS NOT NULL
        )
        OR EXISTS (
            SELECT 1 FROM results_result
            WHERE critical_low IS NOT NULL OR critical_high IS NOT NULL
        )
    THEN
        RAISE EXCEPTION 'results.0007_critical_results cannot be unapplied while calls, '
            'critical comparisons or their history exist.'
            USING ERRCODE = 'object_in_use';
    END IF;
END;
$$;
DROP TRIGGER results_call_complete ON results_resultcall;
DROP FUNCTION results_call_complete();
DROP TRIGGER results_callline_check ON results_callline;
DROP FUNCTION results_callline_check();
DROP TRIGGER results_call_check ON results_resultcall;
DROP FUNCTION results_call_check();
DROP TRIGGER results_call_is_kept ON results_resultcall;
DROP TRIGGER results_callline_is_kept ON results_callline;
DROP FUNCTION results_call_is_kept();
DROP TRIGGER results_result_valid_critical_comparison ON results_result;
DROP FUNCTION results_critical_comparison();
DROP FUNCTION results_revision_records(results_result, results_resultrevision);
ALTER FUNCTION results_revision_records_before_critical(results_result, results_resultrevision)
    RENAME TO results_revision_records;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0011_critical_limits"),
        ("results", "0006_calculated_results"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CallLine",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="ResultCall",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("called_at", models.DateTimeField()),
                ("recipient", models.CharField(max_length=200)),
                (
                    "method",
                    models.CharField(
                        choices=[("phone", "Telephone"), ("in_person", "In person")], max_length=10
                    ),
                ),
                ("read_back", models.BooleanField()),
                ("recorded_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reason", models.TextField(blank=True)),
                ("line_count", models.PositiveIntegerField()),
            ],
            options={
                "ordering": ("recorded_at", "pk"),
            },
        ),
        migrations.AddField(
            model_name="result",
            name="critical_flag",
            field=models.CharField(
                blank=True,
                choices=[("", "Not flagged"), ("low", "Low"), ("high", "High")],
                db_default="",
                default="",
                editable=False,
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="result",
            name="critical_high",
            field=results.models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                editable=False,
                max_digits=18,
                null=True,
                verbose_name="Critical high limit",
            ),
        ),
        migrations.AddField(
            model_name="result",
            name="critical_low",
            field=results.models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                editable=False,
                max_digits=18,
                null=True,
                verbose_name="Critical low limit",
            ),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="critical_flag",
            field=models.CharField(
                blank=True,
                choices=[("", "Not flagged"), ("low", "Low"), ("high", "High")],
                db_default="",
                default="",
                editable=False,
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="critical_high",
            field=results.models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                editable=False,
                max_digits=18,
                null=True,
                verbose_name="Critical high limit",
            ),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="critical_low",
            field=results.models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                editable=False,
                max_digits=18,
                null=True,
                verbose_name="Critical low limit",
            ),
        ),
        migrations.AddIndex(
            model_name="result",
            index=models.Index(
                condition=models.Q(("critical_flag", ""), _negated=True),
                fields=["changed_at", "id"],
                name="result_critical_marked",
            ),
        ),
        migrations.AddField(
            model_name="callline",
            name="revision",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="call_lines",
                to="results.resultrevision",
            ),
        ),
        migrations.AddField(
            model_name="resultcall",
            name="accession",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="result_calls",
                to="accessions.accession",
            ),
        ),
        migrations.AddField(
            model_name="resultcall",
            name="caller",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="resultcall",
            name="recorded_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="resultcall",
            name="replaces",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="replacement",
                to="results.resultcall",
            ),
        ),
        migrations.AddField(
            model_name="callline",
            name="call",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="lines",
                to="results.resultcall",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultcall",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("method__in", ["phone", "in_person"]),
                    (
                        "recipient__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                ),
                name="resultcall_method_and_recipient",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultcall",
            constraint=models.CheckConstraint(
                condition=models.Q(("called_at__lte", models.F("recorded_at"))),
                name="resultcall_time",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultcall",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("caller", models.F("recorded_by")),
                        ("line_count__gt", 0),
                        ("reason", ""),
                        ("replaces__isnull", True),
                    ),
                    models.Q(
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("replaces__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="resultcall_correction",
            ),
        ),
        migrations.AddConstraint(
            model_name="callline",
            constraint=models.UniqueConstraint(fields=("call", "revision"), name="callline_once"),
        ),
        migrations.RunSQL(CREATE, DROP),
    ]
