"""The database rules of results.

A result keeps its order, component, kind, and who entered it first and when, for good; it is
never deleted. Its component is one of those the order's test revision lists, of the kind that
revision gives; a number is in the unit that revision gives the component (or in none when it gives
none), and a choice is a value of the component's list. Each change of a result takes its next
revision, and when the transaction commits, a result's values, who changed it last and when are
those of its revision with that number: a value is never changed without the revision that keeps
it. Revisions are numbered from 1 without a gap, each of its result's kind and fitting the line as
the result does, and are never changed or deleted. A comment on an order keeps its order, takes
its next revision with each change and is never deleted.

The checks that read other rows (the order's test revision, the list of a choice, a result's
latest revision number) decide from reads, so they refuse at an isolation stricter than READ
COMMITTED, as results.services does. Which orders take results, who enters them, the reason for a
change and completing an order are the service's rules; the database keeps identity, history and
consistency. reset_demo, and the test runner's flush, empty the tables with TRUNCATE, which fires
no trigger.

Reversing this migration (dropping the rules) is refused while any record of the results app or
any audit event of one exists (GUARD, the last operation, so the first run on the way down).
"""

from django.db import migrations

ISOLATION = """
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Results are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
"""

CREATE = (
    """
-- The line a value is saved on: a component of the order's test revision, of the kind the
-- revision gives it; a number in the unit the revision gives the component (none when it gives
-- none); a choice a value of the component's list. The order's revision and a choice value's list
-- never change (accessions 0006, catalog 0004), so the reading needs no lock.
CREATE FUNCTION results_line_fits(
    p_order bigint, p_component bigint, p_kind text, p_unit bigint, p_number numeric,
    p_choice bigint
) RETURNS void AS $$
DECLARE
    line jsonb;
BEGIN
    SELECT c INTO line
    FROM accessions_orderedtest o
    JOIN catalog_testrevision r ON r.id = o.test_revision_id
    CROSS JOIN LATERAL jsonb_array_elements(r.content -> 'components') AS c
    WHERE o.id = p_order AND (c ->> 'id')::bigint = p_component;
    IF line IS NULL THEN
        RAISE EXCEPTION 'A result is entered on a component of the order''s test revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF line ->> 'kind' IS DISTINCT FROM p_kind THEN
        RAISE EXCEPTION 'A result is of the kind its component has in the order''s test '
            'revision.' USING ERRCODE = 'check_violation';
    END IF;
    IF p_number IS NOT NULL
        AND p_unit IS DISTINCT FROM (line -> 'unit' ->> 'id')::bigint
    THEN
        RAISE EXCEPTION 'A number is in the unit its component has in the order''s test '
            'revision.' USING ERRCODE = 'check_violation';
    END IF;
    IF p_choice IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM catalog_choicevalue v
        WHERE v.id = p_choice AND v.choice_list_id = (line -> 'choice_list' ->> 'id')::bigint
    ) THEN
        RAISE EXCEPTION 'A choice is a value of its component''s list.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION results_result_rules() RETURNS trigger AS $$
BEGIN
"""
    + ISOLATION
    + """
    IF TG_OP = 'INSERT' THEN
        IF NEW.revision <> 1
            OR NEW.changed_by_id IS DISTINCT FROM NEW.entered_by_id
            OR NEW.changed_at IS DISTINCT FROM NEW.entered_at
        THEN
            RAISE EXCEPTION 'A result is entered at revision 1, its first entry its latest change.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        IF NEW.id IS DISTINCT FROM OLD.id
            OR NEW.order_id IS DISTINCT FROM OLD.order_id
            OR NEW.component_id IS DISTINCT FROM OLD.component_id
            OR NEW.kind IS DISTINCT FROM OLD.kind
            OR NEW.entered_at IS DISTINCT FROM OLD.entered_at
            OR NEW.entered_by_id IS DISTINCT FROM OLD.entered_by_id
        THEN
            RAISE EXCEPTION 'A result keeps its order, its component and kind, and who entered it '
                'first and when.' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.revision IS DISTINCT FROM OLD.revision + 1 THEN
            RAISE EXCEPTION 'Each change of a result takes its next revision.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    PERFORM results_line_fits(
        NEW.order_id, NEW.component_id, NEW.kind, NEW.unit_id, NEW.value_decimal, NEW.choice_id
    );
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_result_rules
    BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW EXECUTE FUNCTION results_result_rules();

CREATE FUNCTION results_result_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Results are kept, never deleted.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_result_is_kept
    BEFORE DELETE ON results_result
    FOR EACH ROW EXECUTE FUNCTION results_result_is_kept();

-- When the transaction commits: a result's values, and who changed it last and when, are those of
-- its revision with its number, and no revision is numbered beyond it.
CREATE FUNCTION results_result_has_its_revision() RETURNS trigger AS $$
DECLARE
    r results_result%ROWTYPE;
    v results_resultrevision%ROWTYPE;
    target bigint;
BEGIN
    IF TG_TABLE_NAME = 'results_result' THEN
        target := NEW.id;
    ELSE
        target := NEW.result_id;
    END IF;
    SELECT * INTO r FROM results_result WHERE id = target;
    SELECT * INTO v FROM results_resultrevision x
    WHERE x.result_id = r.id AND x.number = r.revision;
    IF NOT FOUND
        OR EXISTS (
            SELECT 1 FROM results_resultrevision x
            WHERE x.result_id = r.id AND x.number > r.revision
        )
        OR v.kind IS DISTINCT FROM r.kind
        OR v.value_text IS DISTINCT FROM r.value_text
        OR v.qualifier IS DISTINCT FROM r.qualifier
        OR v.value_decimal::text IS DISTINCT FROM r.value_decimal::text
        OR v.choice_id IS DISTINCT FROM r.choice_id
        OR v.not_done_reason IS DISTINCT FROM r.not_done_reason
        OR v.unit_id IS DISTINCT FROM r.unit_id
        OR v.unit_symbol IS DISTINCT FROM r.unit_symbol
        OR v.collected_on IS DISTINCT FROM r.collected_on
        OR v.age_days IS DISTINCT FROM r.age_days
        OR v.judgement IS DISTINCT FROM r.judgement
        OR v.interval_revision IS DISTINCT FROM r.interval_revision
        OR v.interval_low::text IS DISTINCT FROM r.interval_low::text
        OR v.interval_high::text IS DISTINCT FROM r.interval_high::text
        OR v.interval_unit_symbol IS DISTINCT FROM r.interval_unit_symbol
        OR v.interval_is_demo IS DISTINCT FROM r.interval_is_demo
        OR v.flag IS DISTINCT FROM r.flag
        OR v.is_demo IS DISTINCT FROM r.is_demo
        OR v.changed_at IS DISTINCT FROM r.changed_at
        OR v.changed_by_id IS DISTINCT FROM r.changed_by_id
    THEN
        RAISE EXCEPTION 'A result''s values are those of its latest revision: a change of a '
            'result is saved with the revision that keeps it.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_result_has_its_revision
    AFTER INSERT OR UPDATE ON results_result
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION results_result_has_its_revision();
CREATE CONSTRAINT TRIGGER results_revision_is_its_results
    AFTER INSERT ON results_resultrevision
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION results_result_has_its_revision();

CREATE FUNCTION results_resultrevision_rules() RETURNS trigger AS $$
DECLARE
    held results_result%ROWTYPE;
BEGIN
"""
    + ISOLATION
    + """
    SELECT * INTO held FROM results_result WHERE id = NEW.result_id;
    IF NEW.number IS DISTINCT FROM 1 + COALESCE(
        (SELECT max(number) FROM results_resultrevision WHERE result_id = NEW.result_id), 0
    ) THEN
        RAISE EXCEPTION 'A result''s revisions are numbered from 1 without a gap.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind IS DISTINCT FROM held.kind THEN
        RAISE EXCEPTION 'A revision is of its result''s kind.' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM results_line_fits(
        held.order_id, held.component_id, NEW.kind, NEW.unit_id, NEW.value_decimal, NEW.choice_id
    );
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_resultrevision_rules
    BEFORE INSERT ON results_resultrevision
    FOR EACH ROW EXECUTE FUNCTION results_resultrevision_rules();

CREATE FUNCTION results_resultrevision_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A result''s revisions are kept as they were saved, never changed or deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_resultrevision_is_kept
    BEFORE UPDATE OR DELETE ON results_resultrevision
    FOR EACH ROW EXECUTE FUNCTION results_resultrevision_is_kept();

CREATE FUNCTION results_ordercomment_rules() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A comment on an order is kept, never deleted.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.revision <> 1 THEN
            RAISE EXCEPTION 'A comment on an order is written at revision 1.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.order_id IS DISTINCT FROM OLD.order_id THEN
        RAISE EXCEPTION 'A comment stays on its order.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision IS DISTINCT FROM OLD.revision + 1 THEN
        RAISE EXCEPTION 'Each change of a comment takes its next revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_ordercomment_rules
    BEFORE INSERT OR UPDATE OR DELETE ON results_ordercomment
    FOR EACH ROW EXECUTE FUNCTION results_ordercomment_rules();
"""
)
DROP = """
DROP TRIGGER IF EXISTS results_ordercomment_rules ON results_ordercomment;
DROP FUNCTION IF EXISTS results_ordercomment_rules();
DROP TRIGGER IF EXISTS results_resultrevision_is_kept ON results_resultrevision;
DROP FUNCTION IF EXISTS results_resultrevision_is_kept();
DROP TRIGGER IF EXISTS results_resultrevision_rules ON results_resultrevision;
DROP FUNCTION IF EXISTS results_resultrevision_rules();
DROP TRIGGER IF EXISTS results_revision_is_its_results ON results_resultrevision;
DROP TRIGGER IF EXISTS results_result_has_its_revision ON results_result;
DROP FUNCTION IF EXISTS results_result_has_its_revision();
DROP TRIGGER IF EXISTS results_result_is_kept ON results_result;
DROP FUNCTION IF EXISTS results_result_is_kept();
DROP TRIGGER IF EXISTS results_result_rules ON results_result;
DROP FUNCTION IF EXISTS results_result_rules();
DROP FUNCTION IF EXISTS results_line_fits(bigint, bigint, text, bigint, numeric, bigint);
"""

# Refuse the reverse while any record of the results app is kept (the guard of 0001 refuses the
# same, later). First hold every table of the app, in the order its writers take them, then look.
# Plain SQL, self-contained; the last operation, so the first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision, results_ordercomment
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_result)
        OR EXISTS (SELECT 1 FROM results_resultrevision)
        OR EXISTS (SELECT 1 FROM results_ordercomment)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'results.%')
    THEN
        RAISE EXCEPTION 'Results or their history exist (result lines, their revisions, comments '
            'on orders): this migration is not reversed while they are kept. Nothing of the '
            'results app was changed; a migration of another app unapplied before this refusal '
            'is applied again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("results", "0001_results"),
        ("accessions", "0006_ordered_test_database_rules"),
        ("catalog", "0004_test_catalog_rules"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
