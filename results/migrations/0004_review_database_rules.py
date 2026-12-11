"""The database rules of independent review, and the lock of a reviewed order.

A review is of a complete order, names the revision of the order it was decided on, is numbered
from 1 without a gap for its order, and is never by someone who entered or changed a value of the
order (the author of any revision of any of its results, the first entries included). When the
transaction commits, its latest review has moved the order on: an order is reviewed exactly when
its latest review accepts it, and a review leaves the order at a later revision than the one it
names. An order becomes reviewed only through such a review, at the revision the review names,
taking the next revision; and a reviewed order is kept as it was reviewed: neither it nor any of
its results, their revisions or its comment changes or is added to. An amendment, a later item,
replaces this lock with its own rule.

A completion of an order is recorded on a complete order, numbered from 1 without a gap for it.
Reviews and completions are kept as written, never changed or deleted.

Every check reads the order under a row lock: a review and a completion hold it FOR NO KEY
UPDATE, a write of a result, a revision or a comment FOR SHARE. Each therefore waits for the other
or sees what it committed, whatever path writes; the services hold the order FOR UPDATE already
(results.services and results.reviews, lock step 4), so for them these locks add no wait. These
checks decide from reads, so they refuse at an isolation stricter than READ COMMITTED, as the
services do. Who may review (the capability Can review and release results), what the page showed,
and the reason's wording are the service's rules. reset_demo, and the test runner's flush, empty
the tables with TRUNCATE, which fires no trigger.

Reversing this migration (dropping the rules) is refused while a review, a completion, or an audit
event of one or of an order reviewed or returned exists (GUARD, the last operation, so the first
run on the way down).
"""

from django.db import migrations

ISOLATION = """
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Reviews and results are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
"""

CREATE = (
    """
-- A review: of a complete order, at the order's revision, numbered next, by nobody who entered or
-- changed a value of it. The order's row is held first, so a value saved meanwhile (which holds
-- the row FOR SHARE, results_reviewed_order_is_locked, or FOR UPDATE through the service) has
-- committed or waits, and the reading of its revisions below sees it.
CREATE FUNCTION results_review_rules() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A review is kept as it was written, never changed or deleted.'
            USING ERRCODE = 'check_violation';
    END IF;
"""
    + ISOLATION
    + """
    SELECT status, revision INTO held
    FROM accessions_orderedtest WHERE id = NEW.order_id FOR NO KEY UPDATE;
    IF held.status IS DISTINCT FROM 'complete' THEN
        RAISE EXCEPTION 'A review is of a complete order.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.order_revision IS DISTINCT FROM held.revision THEN
        RAISE EXCEPTION 'A review names the revision of the order it was decided on.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number IS DISTINCT FROM 1 + COALESCE(
        (SELECT max(number) FROM results_review WHERE order_id = NEW.order_id), 0
    ) THEN
        RAISE EXCEPTION 'An order''s reviews are numbered from 1 without a gap.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT 1 FROM results_resultrevision v
        JOIN results_result r ON r.id = v.result_id
        WHERE r.order_id = NEW.order_id AND v.changed_by_id = NEW.reviewed_by_id
    ) OR EXISTS (
        SELECT 1 FROM results_result r
        WHERE r.order_id = NEW.order_id
            AND NEW.reviewed_by_id IN (r.entered_by_id, r.changed_by_id)
    ) THEN
        RAISE EXCEPTION 'Someone who entered or changed a value of an order does not review it.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_review_rules
    BEFORE INSERT OR UPDATE OR DELETE ON results_review
    FOR EACH ROW EXECUTE FUNCTION results_review_rules();

-- When the transaction commits, the order's latest review has moved it on: reviewed exactly when
-- that review accepts it, and at a later revision than the one the review names. The order's row
-- is held since the review was written (results_review_rules), so nothing else has changed it.
CREATE FUNCTION results_review_moves_its_order() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF EXISTS (
        SELECT 1 FROM results_review WHERE order_id = NEW.order_id AND number > NEW.number
    ) THEN
        RETURN NULL;  -- a later review of the order decides
    END IF;
    SELECT status, revision INTO held FROM accessions_orderedtest WHERE id = NEW.order_id;
    IF held.revision <= NEW.order_revision
        OR (NEW.decision = 'accepted') IS DISTINCT FROM (held.status = 'reviewed')
    THEN
        RAISE EXCEPTION 'A review moves its order on: an accepted order is reviewed, a returned '
            'one goes back to the entrant, each at its next revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_review_moves_its_order
    AFTER INSERT ON results_review
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION results_review_moves_its_order();

-- A completion: of a complete order, numbered next. The order's row is held as for a review.
CREATE FUNCTION results_ordercompletion_rules() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A completion of an order is kept as it was written, never changed or '
            'deleted.' USING ERRCODE = 'check_violation';
    END IF;
"""
    + ISOLATION
    + """
    SELECT status INTO held
    FROM accessions_orderedtest WHERE id = NEW.order_id FOR NO KEY UPDATE;
    IF held.status IS DISTINCT FROM 'complete' THEN
        RAISE EXCEPTION 'A completion is recorded for a complete order.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number IS DISTINCT FROM 1 + COALESCE(
        (SELECT max(number) FROM results_ordercompletion WHERE order_id = NEW.order_id), 0
    ) THEN
        RAISE EXCEPTION 'An order''s completions are numbered from 1 without a gap.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_ordercompletion_rules
    BEFORE INSERT OR UPDATE OR DELETE ON results_ordercompletion
    FOR EACH ROW EXECUTE FUNCTION results_ordercompletion_rules();

-- A reviewed order's results, their revisions and its comment are kept as they were reviewed. The
-- order's row is read FOR SHARE: a review under way (which holds it FOR NO KEY UPDATE or FOR
-- UPDATE) has committed or waits, and is seen.
CREATE FUNCTION results_reviewed_order_is_locked() RETURNS trigger AS $$
DECLARE
    target bigint;
    found text;
BEGIN
"""
    + ISOLATION
    + """
    IF TG_TABLE_NAME = 'results_resultrevision' THEN
        SELECT order_id INTO target FROM results_result WHERE id = NEW.result_id;
    ELSE
        target := NEW.order_id;
    END IF;
    SELECT status INTO found FROM accessions_orderedtest WHERE id = target FOR SHARE;
    IF found = 'reviewed' THEN
        RAISE EXCEPTION 'This order is reviewed: its results and comment change only through an '
            'amendment.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_reviewed_order_is_locked
    BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW EXECUTE FUNCTION results_reviewed_order_is_locked();
CREATE TRIGGER results_reviewed_order_is_locked
    BEFORE INSERT ON results_resultrevision
    FOR EACH ROW EXECUTE FUNCTION results_reviewed_order_is_locked();
CREATE TRIGGER results_reviewed_order_is_locked
    BEFORE INSERT OR UPDATE ON results_ordercomment
    FOR EACH ROW EXECUTE FUNCTION results_reviewed_order_is_locked();

-- An order becomes reviewed only through its latest review, which accepts it at the revision it
-- leaves, and takes the next revision; a reviewed order is kept as it was reviewed. Reviews of the
-- order are written under its row lock (results_review_rules), which this update holds.
CREATE FUNCTION results_order_review_state() RETURNS trigger AS $$
DECLARE
    latest record;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status = 'reviewed' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'A reviewed order is kept as it was reviewed: it changes only through '
                'an amendment.' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status = 'reviewed' THEN
        IF TG_OP = 'INSERT' THEN
            RAISE EXCEPTION 'An order is reviewed only by a review that accepts it.'
                USING ERRCODE = 'check_violation';
        END IF;
"""
    + ISOLATION
    + """
        SELECT decision, order_revision INTO latest
        FROM results_review WHERE order_id = NEW.id ORDER BY number DESC LIMIT 1;
        IF latest.decision IS DISTINCT FROM 'accepted'
            OR latest.order_revision IS DISTINCT FROM OLD.revision
            OR NEW.revision IS DISTINCT FROM OLD.revision + 1
        THEN
            RAISE EXCEPTION 'An order is reviewed only by a review that accepts it at the revision '
                'it was reviewed at, and takes its next revision.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_order_review_state
    BEFORE INSERT OR UPDATE ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION results_order_review_state();
"""
)
DROP = """
DROP TRIGGER IF EXISTS results_order_review_state ON accessions_orderedtest;
DROP FUNCTION IF EXISTS results_order_review_state();
DROP TRIGGER IF EXISTS results_reviewed_order_is_locked ON results_ordercomment;
DROP TRIGGER IF EXISTS results_reviewed_order_is_locked ON results_resultrevision;
DROP TRIGGER IF EXISTS results_reviewed_order_is_locked ON results_result;
DROP FUNCTION IF EXISTS results_reviewed_order_is_locked();
DROP TRIGGER IF EXISTS results_ordercompletion_rules ON results_ordercompletion;
DROP FUNCTION IF EXISTS results_ordercompletion_rules();
DROP TRIGGER IF EXISTS results_review_moves_its_order ON results_review;
DROP FUNCTION IF EXISTS results_review_moves_its_order();
DROP TRIGGER IF EXISTS results_review_rules ON results_review;
DROP FUNCTION IF EXISTS results_review_rules();
"""

# Refuse the reverse while a review or a completion is kept, or the history of one, or of an order
# reviewed or returned. First hold both tables, then look. Plain SQL, self-contained; the last
# operation, so the first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE results_review, results_ordercompletion IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_review)
        OR EXISTS (SELECT 1 FROM results_ordercompletion)
        OR EXISTS (
            SELECT 1 FROM core_auditevent
            WHERE object_type IN ('results.review', 'results.ordercompletion')
                OR (object_type = 'accessions.orderedtest'
                    AND action IN ('orderedtest.reviewed', 'orderedtest.returned'))
        )
    THEN
        RAISE EXCEPTION 'Reviews of results or completions of orders exist: the rules that keep '
            'them and lock reviewed orders are not dropped while they are kept. Nothing of the '
            'results app was changed; a migration of another app unapplied before this refusal is '
            'applied again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("results", "0003_review_and_completion"),
        ("accessions", "0006_ordered_test_database_rules"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
