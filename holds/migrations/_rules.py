"""Database rules installed by holds.0001."""

CREATE = """
CREATE FUNCTION holds_change() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Hold history cannot change.' USING ERRCODE = 'check_violation';
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'A result hold needs READ COMMITTED.' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(19564, 0);
    IF TG_TABLE_NAME = 'holds_hold' THEN
        -- Resolve the zone now, so an invalid name cannot later break reviews.
        PERFORM clock_timestamp() AT TIME ZONE NEW.zone;
    ELSIF TG_TABLE_NAME = 'holds_lift' THEN
        IF NOT EXISTS (
            SELECT FROM holds_hold WHERE id = NEW.hold_id AND placed_at <= NEW.lifted_at
        ) THEN
            RAISE EXCEPTION 'The lift must follow the hold.' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        PERFORM FROM holds_hold h
            JOIN accessions_accession a ON a.id = h.accession_id
            JOIN accessions_orderedtest o ON o.accession_id = a.id
            WHERE h.id = NEW.hold_id AND o.id = NEW.order_id
                AND a.status <> 'cancelled' AND o.status <> 'cancelled'
            FOR SHARE OF a, o;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Select live orders of one accession.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER holds_change BEFORE INSERT OR UPDATE OR DELETE ON holds_hold
    FOR EACH ROW EXECUTE FUNCTION holds_change();
CREATE TRIGGER holds_change BEFORE INSERT OR UPDATE OR DELETE ON holds_lift
    FOR EACH ROW EXECUTE FUNCTION holds_change();
CREATE TRIGGER holds_change BEFORE INSERT OR UPDATE OR DELETE ON holds_heldorder
    FOR EACH ROW EXECUTE FUNCTION holds_change();

-- A fixed selection must be complete at commit. Further additions cannot fit.
CREATE FUNCTION holds_selection() RETURNS trigger AS $$
BEGIN
    IF TG_TABLE_NAME = 'holds_hold' THEN
        IF NEW.order_count = (SELECT count(*) FROM holds_heldorder WHERE hold_id = NEW.id) THEN
            RETURN NULL;
        END IF;
    ELSIF NOT EXISTS (
        SELECT h.id FROM (SELECT DISTINCT hold_id FROM additions) a
        JOIN holds_hold h ON h.id = a.hold_id
        JOIN holds_heldorder o ON o.hold_id = h.id
        GROUP BY h.id HAVING count(*) > h.order_count
    ) THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'The held order selection must match the original hold.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER holds_selection AFTER INSERT ON holds_hold
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION holds_selection();
CREATE TRIGGER holds_selection AFTER INSERT ON holds_heldorder
    REFERENCING NEW TABLE AS additions FOR EACH STATEMENT EXECUTE FUNCTION holds_selection();

CREATE FUNCTION holds_check_result() RETURNS trigger AS $$
DECLARE
    checked_at timestamptz;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'A result decision needs READ COMMITTED.' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock_shared(19564, 0);
    checked_at := clock_timestamp();
    IF EXISTS (
        SELECT FROM holds_hold h
        WHERE (checked_at AT TIME ZONE h.zone)::date BETWEEN h.starts_on AND h.ends_on
          AND NOT EXISTS (SELECT FROM holds_lift l WHERE l.hold_id = h.id)
          AND (h.test_id = (SELECT test_id FROM accessions_orderedtest WHERE id = NEW.order_id)
            OR EXISTS (SELECT FROM holds_heldorder o
                       WHERE o.order_id = NEW.order_id AND o.hold_id = h.id))
    ) THEN
        RAISE EXCEPTION 'These results are on hold.'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'results_on_hold';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER holds_check_result BEFORE INSERT ON results_review
    FOR EACH ROW EXECUTE FUNCTION holds_check_result();
CREATE TRIGGER holds_check_result BEFORE INSERT ON reports_reportedorder
    FOR EACH ROW WHEN (NEW.state = 'reviewed') EXECUTE FUNCTION holds_check_result();
"""

DROP = """
LOCK TABLE holds_hold, holds_heldorder, holds_lift, core_auditevent IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM holds_hold)
       OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'holds.%') THEN
        RAISE EXCEPTION 'Keep the result holds and their history.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER holds_check_result ON reports_reportedorder;
DROP TRIGGER holds_check_result ON results_review;
DROP FUNCTION holds_check_result();
DROP TRIGGER holds_selection ON holds_heldorder;
DROP TRIGGER holds_selection ON holds_hold;
DROP FUNCTION holds_selection();
DROP TRIGGER holds_change ON holds_heldorder;
DROP TRIGGER holds_change ON holds_hold;
DROP TRIGGER holds_change ON holds_lift;
DROP FUNCTION holds_change();
"""
