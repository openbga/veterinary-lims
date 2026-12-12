"""Changing the approved sections or their print choice requires a new review."""

from django.db import migrations

CREATE = """
ALTER FUNCTION reports_needs_correction(bigint) RENAME TO reports_needs_correction_before_narrative;
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT reports_needs_correction_before_narrative(test_id) AND NOT EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN results_resultrevision v ON v.id = t.original_id
        JOIN results_result r ON r.id = v.result_id
        WHERE p.order_id = test_id AND r.revision > v.number
          AND r.narrative IS DISTINCT FROM v.narrative
          AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id)
    )
$$ LANGUAGE sql STABLE;
"""

DROP = """
DROP FUNCTION reports_needs_correction(bigint);
ALTER FUNCTION reports_needs_correction_before_narrative(bigint) RENAME TO reports_needs_correction;
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_resultrevision IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_resultrevision WHERE kind = 'narrative') THEN
        RAISE EXCEPTION 'reports.0007_narrative cannot be unapplied while narratives exist. '
            'Run "manage.py migrate" to restore later migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0006_culture_findings"),
        ("results", "0009_narrative"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
