"""Coordinate amendments with the ordered calculation and titre rules.

Both predecessors can be installed independently. Only new instructions need the
joint checks. The calculation service and the database use the same dependency
edges from the frozen formula, never today's component settings.
"""

from django.db import migrations

from ._amendment_rules import GUARD

CREATE = """
-- The worklist, completion and release all compare the same facts. As for
-- numeric scale, a space after a titre qualifier cannot itself be a correction.
ALTER FUNCTION reports_needs_correction(bigint) RENAME TO reports_needs_correction_before_inputs;
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT COALESCE(bool_and(NOT (
        r.revision > v.number AND (
            t.rejudged OR
            (r.qualifier, r.value_decimal, r.titre_reciprocal, r.choice_id, r.not_done_reason,
                CASE WHEN r.kind = 'text' THEN r.value_text END)
            IS DISTINCT FROM
            (v.qualifier, v.value_decimal, v.titre_reciprocal, v.choice_id, v.not_done_reason,
                CASE WHEN v.kind = 'text' THEN v.value_text END)
        )
    )), false)
    FROM reports_amendmenttarget t
    JOIN reports_reportedorder p ON p.id = t.reported_id
    JOIN results_resultrevision v ON v.id = t.original_id
    JOIN results_result r ON r.id = v.result_id
    WHERE p.order_id = test_id
      AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id)
$$ LANGUAGE sql STABLE;

-- Each calculated target must follow a selected input and vice versa. Checking
-- each edge also covers chains and shared inputs, whatever the print order.
-- Check the sealed set once, including when release follows in this transaction.
CREATE FUNCTION reports_amendment_calculations() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        WITH selected AS (
            SELECT p.order_id, r.component_id, t.rejudged
            FROM reports_amendmenttarget t
            JOIN reports_reportedorder p ON p.id = t.reported_id
            JOIN results_resultrevision v ON v.id = t.original_id
            JOIN results_result r ON r.id = v.result_id
            WHERE t.amendment_id = NEW.id
        )
        SELECT FROM results_result r
        LEFT JOIN selected child ON child.order_id = r.order_id
            AND child.component_id = r.component_id
        LEFT JOIN selected a ON a.order_id = r.order_id
            AND a.component_id = (r.calculation #>> '{formula,first}')::bigint
        LEFT JOIN selected b ON b.order_id = r.order_id
            AND b.component_id = (r.calculation #>> '{formula,second}')::bigint
        WHERE r.order_id IN (SELECT order_id FROM selected) AND r.calculation IS NOT NULL
            AND ( (child.component_id IS NOT NULL) <>
                  (a.component_id IS NOT NULL OR b.component_id IS NOT NULL)
                OR COALESCE(child.rejudged, false) <>
                   (COALESCE(a.rejudged, false) OR COALESCE(b.rejudged, false)) )
    ) THEN
        RAISE EXCEPTION 'Select a calculation exactly when an input is selected for amendment.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER reports_amendment_calculations AFTER INSERT ON reports_amendment
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reports_amendment_calculations();

-- The original detail trigger requires all numeric results. A change of
-- species also affects each titre, including those on derived specimens.
-- The result write checks the ordered cutoffs against the new species.
CREATE FUNCTION reports_amendment_titres() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM accessions_specimen s
        JOIN accessions_orderedtest o ON o.specimen_id = s.id
        JOIN results_result r ON r.order_id = o.id AND r.kind = 'titre'
        WHERE s.subject_id = NEW.id AND o.status <> 'cancelled'
          AND NOT EXISTS (
              SELECT FROM reports_amendmenttarget t
              JOIN results_resultrevision v ON v.id = t.original_id
              WHERE v.result_id = r.id AND t.rejudged
                AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id)
          )
    ) THEN
        RAISE EXCEPTION 'Select and rejudge every titre affected by a change of species.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_amendment_titres BEFORE UPDATE ON accessions_subject
    FOR EACH ROW WHEN (OLD.species_id IS DISTINCT FROM NEW.species_id)
    EXECUTE FUNCTION reports_amendment_titres();
"""

DROP = """
DROP TRIGGER reports_amendment_titres ON accessions_subject;
DROP FUNCTION reports_amendment_titres();
DROP TRIGGER reports_amendment_calculations ON reports_amendment;
DROP FUNCTION reports_amendment_calculations();
DROP FUNCTION reports_needs_correction(bigint);
ALTER FUNCTION reports_needs_correction_before_inputs(bigint) RENAME TO reports_needs_correction;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0004_amended_reports"),
        ("results", "0006_calculated_results"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
