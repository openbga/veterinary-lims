"""The database's own rules for runs, whatever path writes them.

- A run is never deleted. Its details stay as created; only its revision grows, one at a time.
- A position is never deleted or rewritten. It can be removed once, and the removal keeps who,
  when and why (the reason's blankness is the model's check constraint).
- A new position holds an open order of the run's own test, on an accession that is not
  cancelled, or a control, and fits the run's layout.
- The run number counter only grows (core.numbering).
"""

from core.numbering import counter_rules_sql

COUNTER_CREATE, COUNTER_DROP = counter_rules_sql("runs_runcounter")

CREATE = (
    COUNTER_CREATE
    + r"""
CREATE FUNCTION runs_run_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A run is kept as recorded.' USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.id, NEW.number, NEW.test_id, NEW.set_up_on, NEW.instrument, NEW.operator_id,
        NEW.layout, NEW.created_at, NEW.created_by_id, NEW.revision)
        IS DISTINCT FROM
       (OLD.id, OLD.number, OLD.test_id, OLD.set_up_on, OLD.instrument, OLD.operator_id,
        OLD.layout, OLD.created_at, OLD.created_by_id, OLD.revision + 1) THEN
        RAISE EXCEPTION 'Keep the run as created; only its revision grows.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_run_guard BEFORE UPDATE OR DELETE ON runs_run
    FOR EACH ROW EXECUTE FUNCTION runs_run_guard();

CREATE FUNCTION runs_position_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.removed_at IS NOT NULL OR NEW.removed_at IS NULL
        OR (NEW.id, NEW.run_id, NEW.number, NEW.order_id, NEW.control, NEW.added_at,
            NEW.added_by_id)
           IS DISTINCT FROM
           (OLD.id, OLD.run_id, OLD.number, OLD.order_id, OLD.control, OLD.added_at,
            OLD.added_by_id) THEN
        RAISE EXCEPTION 'A position is kept as recorded and removed once, with a reason.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_position_guard BEFORE UPDATE OR DELETE ON runs_position
    FOR EACH ROW EXECUTE FUNCTION runs_position_guard();

CREATE FUNCTION runs_position_added() RETURNS trigger AS $$
DECLARE
    held runs_run;
    placed record;
    places integer;
BEGIN
    SELECT * INTO held FROM runs_run WHERE id = NEW.run_id;
    places := COALESCE(
        (array[24, 48, 96, 384])[array_position(
            array['plate_24', 'plate_48', 'plate_96', 'plate_384'], held.layout::text)],
        384);
    IF NEW.removed_at IS NOT NULL OR NEW.number > places THEN
        RAISE EXCEPTION 'Add a position that fits the run''s layout.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.order_id IS NOT NULL THEN
        SELECT o.test_id, o.status, a.status AS accession_status INTO placed
            FROM accessions_orderedtest o JOIN accessions_accession a ON a.id = o.accession_id
            WHERE o.id = NEW.order_id;
        IF placed.test_id IS DISTINCT FROM held.test_id
            OR placed.status NOT IN ('ordered', 'in_progress')
            OR placed.accession_status = 'cancelled' THEN
            RAISE EXCEPTION 'Add an open order of the run''s test.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_position_added BEFORE INSERT ON runs_position
    FOR EACH ROW EXECUTE FUNCTION runs_position_added();
"""
)

DROP = (
    r"""
DROP TRIGGER IF EXISTS runs_position_added ON runs_position;
DROP FUNCTION IF EXISTS runs_position_added();
DROP TRIGGER IF EXISTS runs_position_guard ON runs_position;
DROP FUNCTION IF EXISTS runs_position_guard();
DROP TRIGGER IF EXISTS runs_run_guard ON runs_run;
DROP FUNCTION IF EXISTS runs_run_guard();
"""
    + COUNTER_DROP
)
