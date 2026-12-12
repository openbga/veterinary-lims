"""A reviewed pending entry can be printed, but only on a preliminary report.

Keep every other check from 0002 intact, including the accession lock and the
original release details. Reversal restores the exact function from that migration.
"""

from importlib import import_module

from django.db import migrations

PREVIOUS = (
    import_module("reports.migrations.0002_report_rules")
    .CREATE.partition("CREATE TRIGGER reports_version_rules")[0]
    .replace(
        "CREATE FUNCTION reports_version_rules()",
        "CREATE OR REPLACE FUNCTION reports_version_rules()",
    )
)
DECIDED = "undecided = 0 AND unfinished = 0"
COMPLETE = (
    DECIDED
    + """
        AND NOT EXISTS (
            SELECT FROM accessions_orderedtest o
            JOIN results_result r ON r.order_id = o.id
            WHERE o.accession_id = NEW.accession_id AND o.status = 'reviewed'
              AND r.kind = 'culture' AND r.findings @> '[{"identification":null}]'::jsonb
        )"""
)
if PREVIOUS.count(DECIDED) != 1 or not PREVIOUS.endswith("$$ LANGUAGE plpgsql;\n"):
    raise RuntimeError("Expected the original report version rules from reports.0002.")
CURRENT = PREVIOUS.replace(DECIDED, COMPLETE).replace(
    "is decided and every order is reviewed or cancelled.",
    "is decided, every order is reviewed or cancelled and no identification is pending.",
)

CREATE = """
-- Compare the references and supplied terms without their catalog revision
-- counters. Both original and current records keep those counters in full.
CREATE FUNCTION reports_finding_values(entries jsonb) RETURNS jsonb AS $$
    SELECT jsonb_agg(item #- '{amount,revision}' #- '{identification,revision}' ORDER BY position)
    FROM jsonb_array_elements(entries) WITH ORDINALITY AS items(item, position)
$$ LANGUAGE sql IMMUTABLE STRICT;

ALTER FUNCTION reports_needs_correction(bigint) RENAME TO reports_needs_correction_before_findings;
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT COALESCE(bool_and(NOT (
        r.revision > v.number AND (
            t.rejudged OR
            (r.qualifier, r.value_decimal, r.titre_reciprocal, r.choice_id, r.not_done_reason,
                CASE WHEN r.kind IN ('text', 'culture') THEN r.value_text END,
                reports_finding_values(r.findings))
            IS DISTINCT FROM
            (v.qualifier, v.value_decimal, v.titre_reciprocal, v.choice_id, v.not_done_reason,
                CASE WHEN v.kind IN ('text', 'culture') THEN v.value_text END,
                reports_finding_values(v.findings))
        )
    )), false)
    FROM reports_amendmenttarget t
    JOIN reports_reportedorder p ON p.id = t.reported_id
    JOIN results_resultrevision v ON v.id = t.original_id
    JOIN results_result r ON r.id = v.result_id
    WHERE p.order_id = test_id
      AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id)
$$ LANGUAGE sql STABLE;
"""

DROP = """
DROP FUNCTION reports_needs_correction(bigint);
DROP FUNCTION reports_finding_values(jsonb);
ALTER FUNCTION reports_needs_correction_before_findings(bigint) RENAME TO reports_needs_correction;
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_resultrevision WHERE kind = 'culture') THEN
        RAISE EXCEPTION 'reports.0006_culture_findings cannot be unapplied while findings exist. '
            'Run "manage.py migrate" to restore later migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0005_amendment_inputs"),
        ("results", "0008_culture_findings"),
    ]

    operations = [
        migrations.RunSQL(CURRENT, PREVIOUS),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
