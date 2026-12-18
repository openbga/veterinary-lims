"""The database rules of the method register.

catalog.methods refuses each of these earlier, with a message; the database refuses them whatever
path makes the change (a save, queryset.update, raw SQL), so that what a method was when it was
approved, and the record of who approved it, stay as they were:

- A method's id, test, number, whether it is a demonstration value, and who recorded it when,
  never change. No method is ever deleted.
- A method is written in development: a new row never carries an approval or a retirement, so no
  insert (a migration's included) records that somebody approved something.
- Its status moves only forward: from in development to approved or retired, and from approved to
  retired. Who approved it and when, once written, never change; nor do who retired it, when and
  why. A retired method never changes again in any column.
- An approved method's name, procedure document and summary change only together with a
  correction (catalog_methodcorrection) for the revision the change makes, which keeps the values
  before and after with a reason; the revision goes up by one. In development they change freely.
- The day of an approval or a retirement is the day it is written: the database has no laboratory
  clock, so it reads the UTC date, (now() AT TIME ZONE 'UTC')::date, which no session's time zone
  moves and which is within a day of any laboratory's day, and accepts that date plus or minus one.
  An evidence record is not completed later than the UTC date + 1. catalog.methods is the exact
  rule (the laboratory's day). Only the newly sealed demo can approve its first BVDV-PCR
  method at the fixed instant used for its two historical monthly examples.
- An evidence record never changes, apart from its withdrawal, which once written never changes
  either; no record is ever deleted. A correction is never changed or deleted.
- A test revision that names a method names one of its own test's.

These rules hold what a row is, not the workflow: that the
approver is someone else than the method's authors, that evidence is added only while the method
is not retired, and which method an order may use are catalog.methods' rules.

The historical demo requires turnaround.0002's transaction check. With that migration absent or
reversed, the exception is unavailable and the ordinary date check still applies. reset_demo and
the test runner's flush empty the tables with TRUNCATE, which fires no trigger.

Unapplying removes these rules, so it is refused while any method, evidence record, correction,
file attached to evidence, or audit event of one exists (REFUSE_WHILE_KEPT, the last operation, so
on the reverse it runs first): a refused unapply of 0021 must never leave the tables without
their rules. An empty database reverses cleanly.
"""

from django.db import migrations

REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    -- The checks below decide from what is committed when the locks are held, which a statement
    -- sees only at READ COMMITTED: at a stricter isolation a row committed after the transaction
    -- began would be missed, so the reverse is refused there.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION '% cannot be unapplied at % isolation: run "manage.py migrate catalog" '
            'at READ COMMITTED.', 'catalog.0022_method_register_rules', upper(current_setting('transaction_isolation'))
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    -- Wait for every transaction writing to these tables, then count what it committed: without
    -- the lock, a method recorded in a transaction still open would not be seen here, the removal
    -- of the rules would wait for that transaction and then go ahead with a committed method left
    -- unprotected. The tables are locked in the order a writer takes them (the method, its
    -- evidence or correction, a file, then the audit event), so the two never wait for each other
    -- in a circle. The migration's transaction keeps the locks until it ends, so nothing is written
    -- between this check and the removal of the rules.
    LOCK TABLE catalog_method, catalog_methodevidence, catalog_methodcorrection,
        attachments_attachment, core_auditevent IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_method)
        OR EXISTS (SELECT 1 FROM catalog_methodevidence)
        OR EXISTS (SELECT 1 FROM catalog_methodcorrection)
        OR EXISTS (
            SELECT 1 FROM attachments_attachment WHERE owner_type = 'catalog.methodevidence'
        )
        OR EXISTS (
            SELECT 1 FROM core_auditevent
            WHERE object_type IN (
                'catalog.method', 'catalog.methodevidence', 'catalog.methodcorrection'
            )
        )
    THEN
        RAISE EXCEPTION 'catalog.0022_method_register_rules cannot be unapplied: the database '
            'holds methods, their evidence or files, or the recorded history of one. Removing the '
            'rules would leave them unprotected. Run '
            '"manage.py migrate catalog" to apply the catalog migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""

FUNCTIONS = r"""
CREATE FUNCTION catalog_method_is_written_in_development() RETURNS trigger AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM 'development' THEN
        RAISE EXCEPTION 'A method is recorded in development: its approval or retirement is an '
            'act recorded afterwards, never written with the record.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_is_fixed() RETURNS trigger AS $$
DECLARE
    utc_day date := (now() AT TIME ZONE 'UTC')::date;
    fresh_example boolean := false;
    changed_before jsonb := '{}'::jsonb;
    changed_after jsonb := '{}'::jsonb;
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'The id of a method never changes.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.test_id IS DISTINCT FROM OLD.test_id
        OR NEW.version IS DISTINCT FROM OLD.version
        OR NEW.is_demo IS DISTINCT FROM OLD.is_demo
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
    THEN
        RAISE EXCEPTION 'A method''s test, number and who recorded it never change once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'retired' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'A retired method is kept as it was: nothing about it changes.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status = 'approved' AND NEW.status = 'development' THEN
        RAISE EXCEPTION 'An approved method never goes back to development. Record a new method.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision < OLD.revision THEN
        RAISE EXCEPTION 'A method''s revision never goes back.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- One change, one revision: so every revision a correction names is reached by its own
    -- update, which catalog_method_revision_has_its_change checks at commit.
    IF NEW.revision > OLD.revision + 1 THEN
        RAISE EXCEPTION 'A method''s revision goes up by one with each change.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Who approved it and when are written only by the approval itself (in development to
    -- approved) and never change afterwards: a method retired from development has none.
    IF (NEW.approved_by_id IS DISTINCT FROM OLD.approved_by_id
        OR NEW.approved_on IS DISTINCT FROM OLD.approved_on
        OR NEW.approved_at IS DISTINCT FROM OLD.approved_at)
        AND NOT (OLD.status = 'development' AND NEW.status = 'approved')
    THEN
        RAISE EXCEPTION 'Who approved a method and when are recorded only by its approval, and '
            'never change once recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- No laboratory clock here: the UTC date (no session's time zone moves it) is within a day
    -- of any laboratory's day. catalog.methods writes the laboratory's day, which is exact.
    IF OLD.status = 'development' AND NEW.status = 'approved'
        AND (NEW.approved_on < utc_day - 1 OR NEW.approved_on > utc_day + 1)
    THEN
        -- Only the historical monthly example. Never take a time from the session.
        -- The application verifies the seal. Here the seal, lab, test, method and evidence
        -- must all be fresh writes, including those in the seed services' savepoints.
        IF NEW.is_demo AND NEW.version = 1 AND NEW.procedure_ref = 'DEMO-MOL-02'
            AND NEW.approved_at = now() - interval '2880 hours'
            AND NEW.created_at = NEW.approved_at
            AND NEW.approved_on BETWEEN utc_day - 121 AND utc_day - 119
            AND to_regprocedure('turnaround_seed_write(xid)') IS NOT NULL
        THEN
            SELECT EXISTS (
                SELECT FROM core_lab l, core_auditevent seal, catalog_test t, catalog_methodevidence e
                WHERE l.id = 1 AND seal.action = 'demo.seeded' AND seal.object_type = 'core.lab'
                  AND seal.object_id = '1' AND seal.after->>'seal' ~ '^[a-f0-9]{64}$'
                  AND t.id = NEW.test_id AND t.code = 'BVDV-PCR'
                  AND e.method_id = NEW.id AND e.recorded_at = NEW.approved_at
                  AND e.completed_on < NEW.approved_on AND e.withdrawn_at IS NULL
                  AND turnaround_seed_write(l.xmin) AND turnaround_seed_write(seal.xmin)
                  AND turnaround_seed_write(t.xmin) AND turnaround_seed_write(OLD.xmin)
                  AND turnaround_seed_write(e.xmin)
            ) INTO fresh_example;
        END IF;
        IF NOT fresh_example THEN
            RAISE EXCEPTION 'A method is approved on the day the approval is recorded.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.status = 'retired'
        AND (NEW.retired_on < utc_day - 1 OR NEW.retired_on > utc_day + 1)
    THEN
        RAISE EXCEPTION 'A method is retired on the day the retirement is recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.name IS DISTINCT FROM OLD.name THEN
        changed_before := changed_before || jsonb_build_object('name', OLD.name);
        changed_after := changed_after || jsonb_build_object('name', NEW.name);
    END IF;
    IF NEW.procedure_ref IS DISTINCT FROM OLD.procedure_ref THEN
        changed_before := changed_before || jsonb_build_object('procedure_ref', OLD.procedure_ref);
        changed_after := changed_after || jsonb_build_object('procedure_ref', NEW.procedure_ref);
    END IF;
    IF NEW.summary IS DISTINCT FROM OLD.summary THEN
        changed_before := changed_before || jsonb_build_object('summary', OLD.summary);
        changed_after := changed_after || jsonb_build_object('summary', NEW.summary);
    END IF;
    IF changed_after <> '{}'::jsonb THEN
        IF OLD.status = 'development' AND NEW.status = 'development' THEN
            RETURN NEW;
        END IF;
        -- An approved method's text changes only with the correction of this revision, which
        -- states exactly the fields that change, each with its value before and after.
        IF OLD.status = 'approved' AND NEW.status = 'approved'
            AND NEW.revision = OLD.revision + 1
            AND EXISTS (
                SELECT 1 FROM catalog_methodcorrection
                WHERE method_id = NEW.id AND revision = NEW.revision
                    AND before = changed_before AND after = changed_after
            )
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'An approved method''s name, procedure and summary change only through a '
            'correction with a reason that states exactly what changes, or a new method.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'The method register keeps every record: a method is retired, evidence is '
        'withdrawn, a correction stays; none is deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_evidence_is_dated() RETURNS trigger AS $$
BEGIN
    IF NEW.completed_on > (now() AT TIME ZONE 'UTC')::date + 1 THEN
        RAISE EXCEPTION 'An evidence record''s report is not completed in the future.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_evidence_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.method_id IS DISTINCT FROM OLD.method_id
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.title IS DISTINCT FROM OLD.title
        OR NEW.report_ref IS DISTINCT FROM OLD.report_ref
        OR NEW.completed_on IS DISTINCT FROM OLD.completed_on
        OR NEW.statement IS DISTINCT FROM OLD.statement
        OR NEW.recorded_at IS DISTINCT FROM OLD.recorded_at
        OR NEW.recorded_by_id IS DISTINCT FROM OLD.recorded_by_id
    THEN
        RAISE EXCEPTION 'An evidence record never changes once saved. Withdraw it and record '
            'another.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.withdrawn_at IS NOT NULL AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'An evidence record''s withdrawal never changes once recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_correction_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A method''s correction never changes and is never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_correction_is_written() RETURNS trigger AS $$
DECLARE
    corrected catalog_method%ROWTYPE;
    field text;
BEGIN
    -- The checks below read the method, whose writers hold its row first: at a stricter isolation
    -- they would read a snapshot older than that lock.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION 'A method''s correction is written only at READ COMMITTED isolation, not %.',
            upper(current_setting('transaction_isolation'))
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    SELECT * INTO corrected FROM catalog_method WHERE id = NEW.method_id;
    IF corrected.status IS DISTINCT FROM 'approved' THEN
        RAISE EXCEPTION 'Only an approved method is corrected.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revision IS DISTINCT FROM corrected.revision + 1 THEN
        RAISE EXCEPTION 'A correction is for the method''s next revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF jsonb_typeof(NEW.before) IS DISTINCT FROM 'object'
        OR jsonb_typeof(NEW.after) IS DISTINCT FROM 'object'
        OR NEW.after = '{}'::jsonb
        OR (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(NEW.before) AS key)
            IS DISTINCT FROM
            (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(NEW.after) AS key)
        OR EXISTS (
            SELECT 1 FROM jsonb_object_keys(NEW.after) AS key
            WHERE key NOT IN ('name', 'procedure_ref', 'summary')
        )
    THEN
        RAISE EXCEPTION 'A correction names the method''s name, procedure or summary, each with '
            'its value before and after.'
            USING ERRCODE = 'check_violation';
    END IF;
    FOR field IN SELECT jsonb_object_keys(NEW.before) LOOP
        IF (NEW.before ->> field) IS DISTINCT FROM (to_jsonb(corrected) ->> field) THEN
            RAISE EXCEPTION 'A correction''s value before is the method''s value now.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF (NEW.before ->> field) IS NOT DISTINCT FROM (NEW.after ->> field) THEN
            RAISE EXCEPTION 'A correction names only fields whose value it changes.'
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_correction_was_made() RETURNS trigger AS $$
DECLARE
    corrected catalog_method%ROWTYPE;
    field text;
BEGIN
    -- At commit: the method reached the corrected revision, and when it is still at it, holds
    -- the values the correction says it was given. A correction no change followed is refused.
    SELECT * INTO corrected FROM catalog_method WHERE id = NEW.method_id;
    IF corrected.revision < NEW.revision THEN
        RAISE EXCEPTION 'A correction is written with the change it records.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF corrected.revision = NEW.revision THEN
        FOR field IN SELECT jsonb_object_keys(NEW.after) LOOP
            IF (NEW.after ->> field) IS DISTINCT FROM (to_jsonb(corrected) ->> field) THEN
                RAISE EXCEPTION 'A correction is written with the change it records.'
                    USING ERRCODE = 'check_violation';
            END IF;
        END LOOP;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_revision_has_its_change() RETURNS trigger AS $$
BEGIN
    -- At commit, for each change of a method's revision: a revision that a correction names was
    -- reached by a change of the text that correction states (catalog_method_is_fixed compares
    -- the values when the text changes). A revision that changed no text (evidence added or
    -- withdrawn) has no correction.
    IF NEW.revision IS DISTINCT FROM OLD.revision
        AND NEW.name IS NOT DISTINCT FROM OLD.name
        AND NEW.procedure_ref IS NOT DISTINCT FROM OLD.procedure_ref
        AND NEW.summary IS NOT DISTINCT FROM OLD.summary
        AND EXISTS (
            SELECT 1 FROM catalog_methodcorrection
            WHERE method_id = NEW.id AND revision = NEW.revision
        )
    THEN
        RAISE EXCEPTION 'A correction is written only for a revision that changes the text it '
            'states.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_method_revision_names_own() RETURNS trigger AS $$
BEGIN
    -- A revision written without its method (a process of the release before the register, which
    -- does not know the column, during a deploy) names the test's approved method: every writer
    -- holds the test's row, which an approval holds too, so this reading is the approval's state.
    IF NEW.method_id IS NULL THEN
        IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
        THEN
            RAISE EXCEPTION 'A test revision without its method is written only at READ '
                'COMMITTED isolation, not %: the test''s approved method is read for it.',
                upper(current_setting('transaction_isolation'))
                USING ERRCODE = 'invalid_transaction_state';
        END IF;
        SELECT id INTO NEW.method_id FROM catalog_method
            WHERE test_id = NEW.test_id AND status = 'approved';
        RETURN NEW;
    END IF;
    -- A method's test never changes (catalog_method_is_fixed), so this reading cannot be made
    -- stale by another transaction.
    IF NOT EXISTS (
        SELECT 1 FROM catalog_method WHERE id = NEW.method_id AND test_id = NEW.test_id
    ) THEN
        RAISE EXCEPTION 'A test revision names a method of its own test.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGERS = """
CREATE TRIGGER catalog_method_is_written_in_development
    BEFORE INSERT ON catalog_method
    FOR EACH ROW EXECUTE FUNCTION catalog_method_is_written_in_development();
CREATE TRIGGER catalog_method_is_fixed
    BEFORE UPDATE ON catalog_method
    FOR EACH ROW EXECUTE FUNCTION catalog_method_is_fixed();
CREATE TRIGGER catalog_method_is_kept
    BEFORE DELETE ON catalog_method
    FOR EACH ROW EXECUTE FUNCTION catalog_method_record_is_kept();
CREATE TRIGGER catalog_methodevidence_is_dated
    BEFORE INSERT ON catalog_methodevidence
    FOR EACH ROW EXECUTE FUNCTION catalog_method_evidence_is_dated();
CREATE TRIGGER catalog_methodevidence_is_fixed
    BEFORE UPDATE ON catalog_methodevidence
    FOR EACH ROW EXECUTE FUNCTION catalog_method_evidence_is_fixed();
CREATE TRIGGER catalog_methodevidence_is_kept
    BEFORE DELETE ON catalog_methodevidence
    FOR EACH ROW EXECUTE FUNCTION catalog_method_record_is_kept();
CREATE TRIGGER catalog_methodcorrection_is_kept
    BEFORE UPDATE OR DELETE ON catalog_methodcorrection
    FOR EACH ROW EXECUTE FUNCTION catalog_method_correction_is_kept();
CREATE TRIGGER catalog_methodcorrection_is_written
    BEFORE INSERT ON catalog_methodcorrection
    FOR EACH ROW EXECUTE FUNCTION catalog_method_correction_is_written();
CREATE CONSTRAINT TRIGGER catalog_methodcorrection_was_made
    AFTER INSERT ON catalog_methodcorrection
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_method_correction_was_made();
CREATE CONSTRAINT TRIGGER catalog_method_revision_has_its_change
    AFTER UPDATE OF revision ON catalog_method
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_method_revision_has_its_change();
CREATE TRIGGER catalog_testrevision_names_own_method
    BEFORE INSERT ON catalog_testrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_method_revision_names_own();
"""

DROP = """
DROP TRIGGER IF EXISTS catalog_testrevision_names_own_method ON catalog_testrevision;
DROP TRIGGER IF EXISTS catalog_method_revision_has_its_change ON catalog_method;
DROP TRIGGER IF EXISTS catalog_methodcorrection_was_made ON catalog_methodcorrection;
DROP TRIGGER IF EXISTS catalog_methodcorrection_is_written ON catalog_methodcorrection;
DROP TRIGGER IF EXISTS catalog_methodcorrection_is_kept ON catalog_methodcorrection;
DROP TRIGGER IF EXISTS catalog_methodevidence_is_kept ON catalog_methodevidence;
DROP TRIGGER IF EXISTS catalog_methodevidence_is_fixed ON catalog_methodevidence;
DROP TRIGGER IF EXISTS catalog_methodevidence_is_dated ON catalog_methodevidence;
DROP TRIGGER IF EXISTS catalog_method_is_kept ON catalog_method;
DROP TRIGGER IF EXISTS catalog_method_is_fixed ON catalog_method;
DROP TRIGGER IF EXISTS catalog_method_is_written_in_development ON catalog_method;
DROP FUNCTION IF EXISTS catalog_method_revision_names_own();
DROP FUNCTION IF EXISTS catalog_method_revision_has_its_change();
DROP FUNCTION IF EXISTS catalog_method_correction_was_made();
DROP FUNCTION IF EXISTS catalog_method_correction_is_written();
DROP FUNCTION IF EXISTS catalog_method_correction_is_kept();
DROP FUNCTION IF EXISTS catalog_method_evidence_is_fixed();
DROP FUNCTION IF EXISTS catalog_method_evidence_is_dated();
DROP FUNCTION IF EXISTS catalog_method_record_is_kept();
DROP FUNCTION IF EXISTS catalog_method_is_fixed();
DROP FUNCTION IF EXISTS catalog_method_is_written_in_development();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0021_method_register")]

    operations = [
        migrations.RunSQL(FUNCTIONS + TRIGGERS, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
