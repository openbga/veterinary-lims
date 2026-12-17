"""Keep the ordered calculation and its exact, same-order input revisions."""

from django.db import migrations, models

CREATE = """
ALTER FUNCTION results_revision_records(results_result, results_resultrevision)
    RENAME TO results_revision_records_before_calculations;
CREATE FUNCTION results_revision_records(r results_result, v results_resultrevision)
RETURNS boolean AS $$
    SELECT results_revision_records_before_calculations(r, v)
        AND v.calculation::text IS NOT DISTINCT FROM r.calculation::text
$$ LANGUAGE sql STABLE;

-- A revision's permanent key is (result_id, number). The input must already have
-- its matching revision and belong to this order. Preserve even the scale typed.
CREATE FUNCTION results_calculation_input(p_order bigint, p_component bigint) RETURNS jsonb AS $$
    SELECT jsonb_build_object(
        'component', r.component_id, 'code', c.code,
        'result', v.result_id, 'revision', v.number,
        'value', v.value_text, 'unit', v.unit_symbol,
        'not_done', v.not_done_reason, 'is_demo', v.is_demo
    )
    FROM results_result r
    JOIN results_resultrevision v ON v.result_id = r.id AND v.number = r.revision
    JOIN catalog_component c ON c.id = r.component_id
    WHERE r.order_id = p_order AND r.component_id = p_component AND r.kind = 'numeric'
$$ LANGUAGE sql STABLE;

-- Use quotient and remainder, avoiding any finite-scale division before rounding.
CREATE FUNCTION results_calculated_number(
    operation text, a numeric, b numeric, places integer, rounding text
) RETURNS numeric AS $$
DECLARE
    numerator numeric;
    denominator numeric := 1;
    scaled numeric;
    whole numeric;
    twice_remainder numeric;
BEGIN
    CASE operation
        WHEN 'sum' THEN numerator := a + b;
        WHEN 'difference' THEN numerator := a - b;
        WHEN 'product' THEN numerator := a * b;
        WHEN 'ratio' THEN numerator := a * sign(b); denominator := abs(b);
    END CASE;
    scaled := abs(numerator) * ('1e' || places)::numeric;
    whole := div(scaled, denominator);
    twice_remainder := 2 * mod(scaled, denominator);
    IF twice_remainder > denominator OR (twice_remainder = denominator AND
         (rounding = 'half_up' OR mod(whole, 2) = 1))
    THEN
        whole := whole + 1;
    END IF;
    RETURN round(sign(numerator) * whole * ('1e-' || places)::numeric, places);
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;

CREATE FUNCTION results_calculation_agrees() RETURNS trigger AS $$
DECLARE
    line jsonb;
    f jsonb;
    places integer;
    first_input jsonb;
    second_input jsonb;
    a text;
    b text;
    answer numeric;
    reason text := '';
BEGIN
    -- Serialize writers of both inputs, even outside the service. The order and
    -- its test revision are already held on the normal entry path.
    SELECT l INTO line
    FROM accessions_orderedtest o
    JOIN catalog_testrevision t ON t.id = o.test_revision_id
    CROSS JOIN LATERAL jsonb_array_elements(t.content -> 'components') l
    WHERE o.id = NEW.order_id AND jsonb_path_exists(t.content, '$.components[*].calculation')
        AND (l ->> 'id')::bigint = NEW.component_id
    FOR NO KEY UPDATE OF o;

    f := line -> 'calculation';
    IF f IS NULL THEN
        IF NEW.calculation IS NOT NULL THEN
            RAISE EXCEPTION 'A manual result has no calculation.' USING ERRCODE = 'check_violation';
        END IF;
        IF line IS NOT NULL AND NEW.value_decimal IS NOT NULL AND (
            NEW.value_text !~ '^([<>] ?)?-?(0|[1-9][0-9]{0,11})([.][0-9]{1,6})?$'
            OR length(split_part(NEW.value_text, '.', 2)) > (line ->> 'decimals')::integer
        ) THEN
            RAISE EXCEPTION 'A calculation input fits the ordered precision.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    places := (line ->> 'decimals')::integer;
    first_input := results_calculation_input(NEW.order_id, (f ->> 'first')::bigint);
    second_input := results_calculation_input(NEW.order_id, (f ->> 'second')::bigint);
    IF first_input IS NULL OR second_input IS NULL OR NEW.calculation::text IS DISTINCT FROM
        jsonb_build_object('version', 1, 'formula', f, 'decimals', places,
                           'inputs', jsonb_build_array(first_input, second_input))::text
        OR (NOT NEW.is_demo AND ((first_input ->> 'is_demo')::boolean
                                OR (second_input ->> 'is_demo')::boolean))
    THEN
        RAISE EXCEPTION 'A calculation needs the ordered formula and both current input revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    a := first_input ->> 'value';
    b := second_input ->> 'value';
    IF a = '' OR b = '' THEN
        reason := 'An input was not done.';
    ELSIF a ~ '^[<>]' OR b ~ '^[<>]' THEN
        reason := 'An input has a qualifier. The calculation needs two exact numbers.';
    ELSIF f ->> 'operation' = 'ratio' AND b::numeric = 0 THEN
        reason := 'The second input is zero. A ratio cannot be calculated.';
    ELSE
        answer := results_calculated_number(
            f ->> 'operation', a::numeric, b::numeric, places, f ->> 'rounding'
        );
        IF abs(answer) >= 1000000000000 THEN
            reason := 'The calculated result has more than 12 digits before the decimal point.';
            answer := NULL;
        END IF;
    END IF;
    IF NEW.not_done_reason IS DISTINCT FROM reason
        OR NEW.value_decimal::text IS DISTINCT FROM answer::text
        OR NEW.value_text IS DISTINCT FROM coalesce(answer::text, '') OR NEW.qualifier <> ''
    THEN
        RAISE EXCEPTION 'The result must reproduce the ordered calculation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.calculation = OLD.calculation THEN
        RAISE EXCEPTION 'A calculation changes only with an input revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_result_valid_calculation
    BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW WHEN (NEW.kind = 'numeric' OR NEW.calculation IS NOT NULL)
    EXECUTE FUNCTION results_calculation_agrees();

-- Every direct dependant with both inputs saved must use their latest revisions
-- by commit. Each such write in turn checks its own dependants, including ties.
CREATE FUNCTION results_current_calculations() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM accessions_orderedtest o
        JOIN catalog_testrevision t ON t.id = o.test_revision_id
        CROSS JOIN LATERAL jsonb_array_elements(t.content -> 'components') l
        JOIN results_result a ON a.order_id = o.id
            AND a.component_id = (l #>> '{calculation,first}')::bigint
        JOIN results_result b ON b.order_id = o.id
            AND b.component_id = (l #>> '{calculation,second}')::bigint
        LEFT JOIN results_result r ON r.order_id = o.id AND r.component_id = (l ->> 'id')::bigint
        WHERE o.id = NEW.order_id AND l ? 'calculation'
            AND NEW.id IN (a.id, b.id)
            AND ((r.calculation #>> '{inputs,0,revision}')::integer IS DISTINCT FROM a.revision
              OR (r.calculation #>> '{inputs,1,revision}')::integer IS DISTINCT FROM b.revision)
    ) THEN
        RAISE EXCEPTION 'Save the calculation with its latest inputs in the same transaction.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_current_calculations
    AFTER INSERT OR UPDATE ON results_result
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.kind = 'numeric')
    EXECUTE FUNCTION results_current_calculations();
"""

DROP = """
DROP TRIGGER results_current_calculations ON results_result;
DROP FUNCTION results_current_calculations();
DROP TRIGGER results_result_valid_calculation ON results_result;
DROP FUNCTION results_calculation_agrees();
DROP FUNCTION results_calculated_number(text, numeric, numeric, integer, text);
DROP FUNCTION results_calculation_input(bigint, bigint);
DROP FUNCTION results_revision_records(results_result, results_resultrevision);
ALTER FUNCTION results_revision_records_before_calculations(results_result, results_resultrevision)
    RENAME TO results_revision_records;
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_result WHERE calculation IS NOT NULL)
        OR EXISTS (SELECT 1 FROM results_resultrevision WHERE calculation IS NOT NULL)
    THEN
        RAISE EXCEPTION 'results.0006_calculated_results cannot be unapplied while calculated '
            'results or their history exist. Run "manage.py migrate" to restore later migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0010_calculation_settings"),
        ("results", "0005_titre_results"),
    ]

    operations = [
        migrations.AddField(
            model_name="result",
            name="calculation",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="calculation",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
