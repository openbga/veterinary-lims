"""The database's own rules for controls and run acceptance (migration 0002), whatever path writes.

- A run's details stay as created and its revision grows one at a time (migration 0001). Its
  decision is taken once, from undecided to accepted or rejected, with the next revision; a
  decided run no longer changes. That someone other than the operator decides, and that a
  rejection has a reason, are the model's check constraints.
- A position's control material never changes, and nothing is removed from a decided run (a
  rejection removes its orders before it records the decision). A new position naming a material holds a control
  of an active material of the run's own test, and nothing is added to a decided run.
- A control reading is never changed or deleted. A new one is for a current control of an
  undecided run that names a material, on a numeric line of the material's test, numbered next
  after the line's earlier readings.
- A control range belongs to a numeric line of its material's test, and a material's test never
  changes.

Reversing restores the rules of migration 0001 exactly.
"""

from . import _rules

CREATE = r"""
CREATE OR REPLACE FUNCTION runs_run_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A run is kept as recorded.' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.decision <> '' OR (
        (NEW.id, NEW.number, NEW.test_id, NEW.set_up_on, NEW.instrument, NEW.operator_id,
         NEW.layout, NEW.created_at, NEW.created_by_id, NEW.revision)
        IS DISTINCT FROM
        (OLD.id, OLD.number, OLD.test_id, OLD.set_up_on, OLD.instrument, OLD.operator_id,
         OLD.layout, OLD.created_at, OLD.created_by_id, OLD.revision + 1)) THEN
        RAISE EXCEPTION 'Keep the run as created; only its revision grows until it is decided.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION runs_position_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.removed_at IS NOT NULL OR NEW.removed_at IS NULL
        OR (SELECT decision FROM runs_run WHERE id = OLD.run_id) <> ''
        OR (NEW.id, NEW.run_id, NEW.number, NEW.order_id, NEW.control, NEW.material_id,
            NEW.added_at, NEW.added_by_id)
           IS DISTINCT FROM
           (OLD.id, OLD.run_id, OLD.number, OLD.order_id, OLD.control, OLD.material_id,
            OLD.added_at, OLD.added_by_id) THEN
        RAISE EXCEPTION 'A position is kept as recorded and removed once, with a reason.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION runs_position_added() RETURNS trigger AS $$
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
    IF held.decision <> '' THEN
        RAISE EXCEPTION 'A decided run no longer changes.' USING ERRCODE = 'check_violation';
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
    IF NEW.material_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM runs_controlmaterial m
        WHERE m.id = NEW.material_id AND m.test_id = held.test_id AND m.is_active) THEN
        RAISE EXCEPTION 'Add a control of an active material of the run''s test.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION runs_controlmaterial_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A control material is retired, not deleted.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.id, NEW.test_id, NEW.created_at, NEW.created_by_id)
        IS DISTINCT FROM (OLD.id, OLD.test_id, OLD.created_at, OLD.created_by_id)
        OR NEW.revision <> OLD.revision + 1 THEN
        RAISE EXCEPTION 'A control material keeps its test; each change takes its next revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_controlmaterial_guard BEFORE UPDATE OR DELETE ON runs_controlmaterial
    FOR EACH ROW EXECUTE FUNCTION runs_controlmaterial_guard();

CREATE FUNCTION runs_controlrange_line() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.material_id, NEW.component_id)
        IS DISTINCT FROM (OLD.material_id, OLD.component_id) THEN
        RAISE EXCEPTION 'A range stays on its material and line.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM runs_controlmaterial m JOIN catalog_component c ON c.test_id = m.test_id
        WHERE m.id = NEW.material_id AND c.id = NEW.component_id AND c.kind = 'numeric') THEN
        RAISE EXCEPTION 'A range is for a numeric line of the material''s test.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_controlrange_line BEFORE INSERT OR UPDATE ON runs_controlrange
    FOR EACH ROW EXECUTE FUNCTION runs_controlrange_line();

CREATE FUNCTION runs_controlreading_guard() RETURNS trigger AS $$
DECLARE
    found record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A control reading is kept as recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT p.removed_at, p.material_id, r.decision, m.test_id INTO found
        FROM runs_position p
        JOIN runs_run r ON r.id = p.run_id
        LEFT JOIN runs_controlmaterial m ON m.id = p.material_id
        WHERE p.id = NEW.position_id;
    IF found.removed_at IS NOT NULL OR found.material_id IS NULL OR found.decision <> ''
        OR NOT EXISTS (
            SELECT 1 FROM catalog_component c
            WHERE c.id = NEW.component_id AND c.test_id = found.test_id AND c.kind = 'numeric')
        OR NEW.number <> 1 + COALESCE((
            SELECT max(number) FROM runs_controlreading
            WHERE position_id = NEW.position_id AND component_id = NEW.component_id), 0) THEN
        RAISE EXCEPTION 'Record the next value of a numeric line on a current control of an undecided run.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER runs_controlreading_guard BEFORE INSERT OR UPDATE OR DELETE ON runs_controlreading
    FOR EACH ROW EXECUTE FUNCTION runs_controlreading_guard();
"""

DROP = (
    r"""
DROP TRIGGER IF EXISTS runs_controlreading_guard ON runs_controlreading;
DROP FUNCTION IF EXISTS runs_controlreading_guard();
DROP TRIGGER IF EXISTS runs_controlrange_line ON runs_controlrange;
DROP FUNCTION IF EXISTS runs_controlrange_line();
DROP TRIGGER IF EXISTS runs_controlmaterial_guard ON runs_controlmaterial;
DROP FUNCTION IF EXISTS runs_controlmaterial_guard();
"""
    # Migration 0001's rules, as it created them.
    + _rules.DROP
    + _rules.CREATE
)
