"""Database rules changed by holds.0002: a run hold also blocks review and release."""

_CHECK = """
CREATE OR REPLACE FUNCTION holds_check_result() RETURNS trigger AS $$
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
                       WHERE o.order_id = NEW.order_id AND o.hold_id = h.id)%s)
    ) THEN
        RAISE EXCEPTION 'These results are on hold.'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'results_on_hold';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# An order covered by a run hold while it stays on the run.
_RUN = """
            OR EXISTS (SELECT FROM runs_position p
                       WHERE p.run_id = h.run_id AND p.order_id = NEW.order_id
                         AND p.removed_at IS NULL)"""

CREATE = _CHECK % _RUN

DROP = (
    """
LOCK TABLE holds_hold IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM holds_hold WHERE run_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Keep the run holds and their history.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
    + _CHECK % ""
)
