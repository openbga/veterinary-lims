"""PostgreSQL rules installed by reports.0004.

No old row is rewritten. The review and receipt triggers keep their original functions.
A separate path handles the one authorized reopen transition, the return of a reopened
order to its acceptance when its amendment is withdrawn, and a change to a subject's
copied facts. Each of those paths is closed again on rollback of the migration.
"""

CREATE = """
CREATE FUNCTION reports_amendment_isolation() RETURNS void AS $$
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Amendments require READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

-- An amendment is open until a release names it or a supervisor withdraws it.
CREATE FUNCTION reports_amendment_open(instruction_id bigint) RETURNS boolean AS $$
    SELECT NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = instruction_id)
        AND NOT EXISTS (
            SELECT FROM reports_amendmentwithdrawal WHERE amendment_id = instruction_id
        )
$$ LANGUAGE sql STABLE;

-- What the amendment service and worklist require at completion. A change followed
-- by a return to the original value is not itself a correction. Numeric scale is
-- immaterial. New judgement inputs have a fresh revision even when the value stays.
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT COALESCE(bool_and(NOT (
        r.revision > v.number AND (
            t.rejudged OR
            (r.qualifier, r.value_decimal, r.choice_id, r.not_done_reason,
                CASE WHEN r.value_decimal IS NULL AND r.choice_id IS NULL THEN r.value_text END)
            IS DISTINCT FROM
            (v.qualifier, v.value_decimal, v.choice_id, v.not_done_reason,
                CASE WHEN v.value_decimal IS NULL AND v.choice_id IS NULL THEN v.value_text END)
        )
    )), false)
    FROM reports_amendmenttarget t
    JOIN reports_reportedorder p ON p.id = t.reported_id
    JOIN results_resultrevision v ON v.id = t.original_id
    JOIN results_result r ON r.id = v.result_id
    WHERE p.order_id = test_id AND reports_amendment_open(t.amendment_id)
$$ LANGUAGE sql STABLE;

-- Before and after are stored on the instruction, outside the public copy and audit.
-- Verify both sides. Account for the display name inherited from the shared animal
-- until this accession first corrects it. Times are compared as instants.
CREATE FUNCTION reports_verify_details(case_id bigint, changes jsonb, side integer)
RETURNS void AS $$
DECLARE
    item record;
    field record;
    actual jsonb;
    expected text;
    allowed text[];
BEGIN
    IF jsonb_typeof(changes) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'An amendment records named changes.' USING ERRCODE = 'check_violation';
    END IF;
    FOR item IN SELECT * FROM jsonb_each(changes) LOOP
        IF item.key = 'accession' THEN
            SELECT to_jsonb(a) INTO actual FROM accessions_accession a WHERE id = case_id;
            allowed := ARRAY['client_reference', 'veterinarian_id', 'veterinarian_licence',
                'owner_id', 'owner_name', 'collection_premises_id', 'collected_on',
                'received_at', 'priority', 'purpose'];
        ELSE
            SELECT to_jsonb(s) || jsonb_build_object('amended_name', COALESCE(s.amended_name, a.name))
            INTO actual FROM accessions_subject s JOIN animals_animal a ON a.id = s.animal_id
            WHERE s.id::text = item.key AND s.accession_id = case_id;
            allowed := ARRAY['amended_name', 'species_id', 'breed_id', 'breed_text', 'sex',
                'birth_date', 'estimated_age_value', 'estimated_age_unit', 'estimated_age_given_on'];
        END IF;
        IF actual IS NULL OR item.value = '{}'::jsonb OR jsonb_typeof(item.value) <> 'object' THEN
            RAISE EXCEPTION 'Correct details of this accession and its own animals only.'
                USING ERRCODE = 'check_violation';
        END IF;
        FOR field IN SELECT * FROM jsonb_each(item.value) LOOP
            expected := field.value ->> side;
            IF NOT field.key = ANY(allowed)
                OR jsonb_typeof(field.value) <> 'array'
                OR jsonb_array_length(field.value) <> 2
                OR field.value->>0 IS NOT DISTINCT FROM field.value->>1
                OR (CASE WHEN field.key = 'received_at'
                    THEN (actual->>field.key)::timestamptz IS DISTINCT FROM expected::timestamptz
                    ELSE actual->>field.key IS DISTINCT FROM expected END)
            THEN
                RAISE EXCEPTION 'An amended detail must agree with its recorded change.'
                    USING ERRCODE = 'check_violation';
            END IF;
        END LOOP;
    END LOOP;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION reports_open_amendment() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'An amendment and its reason are kept as opened.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM reports_amendment_isolation();
    SELECT a.id, a.status INTO held FROM accessions_accession a
        JOIN reports_reportversion v ON v.accession_id = a.id
        WHERE v.id = NEW.base_id FOR UPDATE OF a;
    IF held.id IS NULL OR held.status NOT IN ('final', 'preliminary', 'amended')
        OR NEW.base_id IS DISTINCT FROM (
            SELECT id FROM reports_reportversion WHERE accession_id = held.id
            ORDER BY number DESC LIMIT 1
        )
    THEN
        RAISE EXCEPTION 'Only the latest released version can be amended.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- A withdrawn amendment leaves its version current, so the version can take another.
    IF EXISTS (
        SELECT FROM reports_amendment m JOIN reports_reportversion b ON b.id = m.base_id
        WHERE b.accession_id = held.id AND reports_amendment_open(m.id)
    ) THEN
        RAISE EXCEPTION 'Only one amendment can be open at a time.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM reports_verify_details(held.id, NEW.details, 0);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_open_amendment BEFORE INSERT OR UPDATE OR DELETE ON reports_amendment
    FOR EACH ROW EXECUTE FUNCTION reports_open_amendment();

CREATE FUNCTION reports_name_target() RETURNS trigger AS $$
DECLARE
    instruction record;
    entry record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'An amendment target is kept as selected.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM reports_amendment_isolation();
    SELECT * INTO instruction FROM reports_amendment WHERE id = NEW.amendment_id FOR UPDATE;
    SELECT p.version_id, p.state, p.order_id, p.review_id, o.status,
        v.number, r.revision, r.order_id AS result_order
    INTO entry FROM reports_reportedorder p
        JOIN accessions_orderedtest o ON o.id = p.order_id
        JOIN results_resultrevision v ON v.id = NEW.original_id
        JOIN results_result r ON r.id = v.result_id
        WHERE p.id = NEW.reported_id FOR SHARE OF o, r;
    IF instruction.id IS NULL OR entry.version_id IS DISTINCT FROM instruction.base_id
        OR entry.state <> 'reviewed' OR entry.status <> 'reviewed'
        OR entry.result_order <> entry.order_id OR entry.number <> entry.revision
        OR entry.review_id IS DISTINCT FROM (
            SELECT id FROM results_review WHERE order_id = entry.order_id
            ORDER BY number DESC LIMIT 1
        )
        OR (NEW.rejudged AND instruction.details = '{}'::jsonb)
        OR NOT reports_amendment_open(NEW.amendment_id)
        OR instruction.target_count <= (
            SELECT count(*) FROM reports_amendmenttarget WHERE amendment_id = NEW.amendment_id
        )
    THEN
        RAISE EXCEPTION 'Select only the original reviewed results at amendment opening.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_name_target BEFORE INSERT OR UPDATE OR DELETE ON reports_amendmenttarget
    FOR EACH ROW EXECUTE FUNCTION reports_name_target();

-- Keep the ordinary review transition checks unchanged. Only a move from reviewed to in
-- progress, and from in progress straight back to reviewed, go through the new triggers.
-- A fresh acceptance can never reuse a previous instruction, even if the next version has
-- yet to be released.
DROP TRIGGER results_order_review_state ON accessions_orderedtest;
CREATE TRIGGER results_order_review_state BEFORE UPDATE ON accessions_orderedtest
    FOR EACH ROW WHEN (
        (OLD.status <> 'reviewed' OR NEW.status <> 'in_progress')
        AND (OLD.status <> 'in_progress' OR NEW.status <> 'reviewed')
    )
    EXECUTE FUNCTION results_order_review_state();
CREATE TRIGGER reports_review_at_insert BEFORE INSERT ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION results_order_review_state();
CREATE FUNCTION reports_reopen_order() RETURNS trigger AS $$
BEGIN
    PERFORM reports_amendment_isolation();
    IF NEW.revision <> OLD.revision + 1
        OR to_jsonb(NEW) - ARRAY['revision','status'] IS DISTINCT FROM
           to_jsonb(OLD) - ARRAY['revision','status']
        OR NOT EXISTS (
            SELECT FROM reports_amendmenttarget t
            JOIN reports_reportedorder p ON p.id = t.reported_id
            WHERE p.order_id = OLD.id
            AND p.review_id = (
                SELECT id FROM results_review WHERE order_id = OLD.id ORDER BY number DESC LIMIT 1
            )
            AND reports_amendment_open(t.amendment_id)
        )
    THEN
        RAISE EXCEPTION 'An order is kept as it was reviewed unless reopened for amendment.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_reopen_order BEFORE UPDATE ON accessions_orderedtest
    FOR EACH ROW WHEN (OLD.status = 'reviewed' AND NEW.status = 'in_progress')
    EXECUTE FUNCTION reports_reopen_order();

-- In progress straight to reviewed: an ordinary acceptance at the order's revision, as
-- results_order_review_state requires, or the return of a reopened order to the acceptance
-- its base version reports, once its amendment is withdrawn with nothing corrected and no
-- other amendment holds the order open.
CREATE FUNCTION reports_restore_order() RETURNS trigger AS $$
DECLARE
    latest record;
BEGIN
    PERFORM reports_amendment_isolation();
    SELECT id, decision, order_revision INTO latest
        FROM results_review WHERE order_id = NEW.id ORDER BY number DESC LIMIT 1;
    IF NEW.revision IS NOT DISTINCT FROM OLD.revision + 1
        AND latest.decision IS NOT DISTINCT FROM 'accepted'
        AND (
            latest.order_revision IS NOT DISTINCT FROM OLD.revision
            OR (
                to_jsonb(NEW) - ARRAY['revision','status'] IS NOT DISTINCT FROM
                    to_jsonb(OLD) - ARRAY['revision','status']
                AND NOT EXISTS (
                    SELECT FROM reports_amendmenttarget t
                    JOIN reports_reportedorder p ON p.id = t.reported_id
                    WHERE p.order_id = OLD.id AND reports_amendment_open(t.amendment_id)
                )
                AND EXISTS (
                    SELECT FROM reports_amendmenttarget t
                    JOIN reports_reportedorder p ON p.id = t.reported_id
                    JOIN reports_amendmentwithdrawal w ON w.amendment_id = t.amendment_id
                    WHERE p.order_id = OLD.id AND p.review_id = latest.id
                )
                AND NOT EXISTS (
                    SELECT FROM reports_amendmenttarget t
                    JOIN reports_reportedorder p ON p.id = t.reported_id
                    JOIN reports_amendmentwithdrawal w ON w.amendment_id = t.amendment_id
                    JOIN results_resultrevision v ON v.id = t.original_id
                    JOIN results_result r ON r.id = v.result_id
                    WHERE p.order_id = OLD.id AND p.review_id = latest.id
                        AND r.revision <> v.number
                )
            )
        )
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'An order is reviewed only by a review that accepts it at the revision '
        'it was reviewed at, and takes its next revision.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_restore_order BEFORE UPDATE ON accessions_orderedtest
    FOR EACH ROW WHEN (OLD.status = 'in_progress' AND NEW.status = 'reviewed')
    EXECUTE FUNCTION reports_restore_order();

-- A direct completion or re-acceptance must not strand a reopened order without
-- any correction. The result service applies the same rule to the final state
-- of edits to an already complete order.
CREATE FUNCTION reports_correction_required() RETURNS trigger AS $$
BEGIN
    IF reports_needs_correction(NEW.id) THEN
        RAISE EXCEPTION 'Correct a selected result before completing or reviewing this order.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_correction_required BEFORE UPDATE ON accessions_orderedtest
    FOR EACH ROW WHEN (OLD.status <> NEW.status AND NEW.status IN ('complete','reviewed'))
    EXECUTE FUNCTION reports_correction_required();

-- A transaction (including a demonstration seed) can accept, release and reopen
-- before the deferred review check runs. An intervening release is itself proof
-- that the order was reviewed at the correct revision.
CREATE OR REPLACE FUNCTION results_review_moves_its_order() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF EXISTS (
        SELECT FROM results_review WHERE order_id = NEW.order_id AND number > NEW.number
    ) OR EXISTS (
        SELECT FROM reports_amendmenttarget t
            JOIN reports_reportedorder p ON p.id = t.reported_id WHERE p.review_id = NEW.id
    ) THEN
        RETURN NULL;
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

CREATE FUNCTION reports_selected_lines() RETURNS trigger AS $$
DECLARE
    order_key bigint;
    line bigint;
BEGIN
    IF TG_TABLE_NAME = 'results_resultrevision' THEN
        line := NEW.result_id;
        SELECT order_id INTO order_key FROM results_result WHERE id = line;
    ELSIF TG_TABLE_NAME = 'results_ordercomment' THEN
        order_key := NEW.order_id;
    ELSE
        order_key := NEW.order_id;
        line := NEW.id;
    END IF;
    PERFORM FROM accessions_orderedtest WHERE id = order_key FOR SHARE;
    IF EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN results_resultrevision v ON v.id = t.original_id
        WHERE p.order_id = order_key AND reports_amendment_open(t.amendment_id)
        HAVING count(*) > 0 AND NOT COALESCE(bool_or(v.result_id = line), false)
    ) THEN
        RAISE EXCEPTION 'Only selected result lines of a reopened order may change.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_selected_lines BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW EXECUTE FUNCTION reports_selected_lines();
CREATE TRIGGER reports_selected_lines BEFORE INSERT ON results_resultrevision
    FOR EACH ROW EXECUTE FUNCTION reports_selected_lines();
CREATE TRIGGER reports_selected_lines BEFORE INSERT OR UPDATE ON results_ordercomment
    FOR EACH ROW EXECUTE FUNCTION reports_selected_lines();

-- The same exact ages as animals.vocabulary.age_at, including a specimen's
-- own day and an unknown age before the estimate begins.
CREATE FUNCTION reports_age_on(subject_row jsonb, day date) RETURNS numeric AS $$
DECLARE
    days numeric;
BEGIN
    IF subject_row->>'birth_date' IS NOT NULL THEN
        days := day - (subject_row->>'birth_date')::date;
    ELSE
        days := (subject_row->>'estimated_age_value')::numeric *
            CASE subject_row->>'estimated_age_unit'
                WHEN 'days' THEN 1 WHEN 'weeks' THEN 7
                WHEN 'months' THEN 30.4375 WHEN 'years' THEN 365.25 END
            + (day - (subject_row->>'estimated_age_given_on')::date);
    END IF;
    RETURN CASE WHEN days >= 0 THEN days END;
END;
$$ LANGUAGE plpgsql STABLE;

-- Check the *required* orders when their inputs change. Checking only the
-- supplied targets at release would miss omitted lines. Run before the service
-- clears an own specimen date which now equals the accession's collection day.
CREATE FUNCTION reports_check_impact(case_id bigint, subject_key bigint,
    before_row jsonb, after_row jsonb, instruction_id bigint) RETURNS void AS $$
BEGIN
    IF subject_key IS NULL AND before_row->>'collected_on' = after_row->>'collected_on' THEN
        RETURN;
    END IF;
    IF subject_key IS NOT NULL AND (after_row->>'birth_date') IS NOT NULL AND EXISTS (
        SELECT FROM accessions_accession a
        LEFT JOIN accessions_specimen s ON s.accession_id = a.id AND s.subject_id = subject_key
        WHERE a.id = case_id AND (after_row->>'birth_date')::date >
            LEAST(a.collected_on, s.collected_on)
    ) THEN
        RAISE EXCEPTION 'An animal cannot be born after collection.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        WITH RECURSIVE dates(id, own_day, day) AS (
            SELECT s.id, s.collected_on, COALESCE(s.collected_on, a.collected_on)
            FROM accessions_specimen s JOIN accessions_accession a ON a.id = s.accession_id
            WHERE s.accession_id = case_id AND s.parent_id IS NULL
              AND (subject_key IS NULL OR s.subject_id = subject_key)
            UNION ALL
            SELECT child.id, parent.own_day, parent.day
            FROM dates parent JOIN accessions_specimen child ON child.parent_id = parent.id
        )
        SELECT FROM dates d JOIN accessions_orderedtest o ON o.specimen_id = d.id
        LEFT JOIN results_result r ON r.order_id = o.id AND r.kind = 'numeric'
        WHERE o.status <> 'cancelled' AND (o.status = 'reviewed' OR r.id IS NOT NULL)
        AND CASE WHEN subject_key IS NULL THEN d.own_day IS NULL
            ELSE (before_row->'species_id', before_row->'breed_id', before_row->'sex',
                  reports_age_on(before_row, d.day))
              IS DISTINCT FROM
                 (after_row->'species_id', after_row->'breed_id', after_row->'sex',
                  reports_age_on(after_row, d.day))
            END
        AND NOT EXISTS (
            SELECT FROM reports_amendmenttarget t
            JOIN reports_reportedorder p ON p.id = t.reported_id
            JOIN results_resultrevision v ON v.id = t.original_id
            WHERE t.amendment_id = instruction_id AND t.rejudged AND p.order_id = o.id
              AND (r.id IS NULL OR v.result_id = r.id)
        )
    ) THEN
        RAISE EXCEPTION 'Select and rejudge every affected order and numeric result.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

-- On ordinary updates retain the identity, ownership and cancellation rules.
-- When the copied basis changes require an open, matching detail instruction too.
DROP TRIGGER accessions_subject_rules ON accessions_subject;
CREATE TRIGGER accessions_subject_rules BEFORE INSERT ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION accessions_subject_rules();
CREATE FUNCTION reports_detail_scope() RETURNS trigger AS $$
DECLARE
    case_id bigint;
    item text;
    permitted text[];
    fields jsonb;
    current_status text;
    instruction_id bigint;
BEGIN
    IF TG_TABLE_NAME = 'accessions_subject' THEN
        IF TG_OP = 'INSERT' THEN
            IF NEW.amended_name IS NOT NULL THEN
                RAISE EXCEPTION 'A new subject takes its name from its animal.'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END IF;
        case_id := OLD.accession_id;
        item := OLD.id::text;
        permitted := ARRAY['age_days', 'age_estimated', 'age_text'];
        SELECT status INTO current_status FROM accessions_accession WHERE id = case_id FOR SHARE;
        IF current_status = 'cancelled' THEN
            RAISE EXCEPTION 'A cancelled accession is kept as it was cancelled.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.breed_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM animals_breed WHERE id = NEW.breed_id AND species_id = NEW.species_id
        ) THEN
            RAISE EXCEPTION 'A subject keeps a breed of its species.' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        case_id := OLD.id;
        item := 'accession';
        permitted := ARRAY['status', 'revision'];
        IF OLD.status NOT IN ('final', 'amended', 'preliminary') THEN
            RETURN NEW;
        END IF;
    END IF;
    IF to_jsonb(NEW) - permitted IS NOT DISTINCT FROM to_jsonb(OLD) - permitted THEN
        RETURN NEW;
    END IF;
    PERFORM reports_amendment_isolation();
    SELECT m.id, m.details->item INTO instruction_id, fields FROM reports_amendment m
        JOIN reports_reportversion b ON b.id = m.base_id
        WHERE b.accession_id = case_id AND reports_amendment_open(m.id);
    IF NOT FOUND AND item = 'accession' THEN
        RETURN NEW; -- the ordinary correction service
    END IF;
    IF fields IS NULL OR to_jsonb(NEW) - permitted - ARRAY(SELECT jsonb_object_keys(fields))
        IS DISTINCT FROM to_jsonb(OLD) - permitted - ARRAY(SELECT jsonb_object_keys(fields))
        OR EXISTS (
            SELECT FROM jsonb_each(fields) f WHERE
            CASE WHEN f.key = 'received_at'
                THEN (to_jsonb(NEW)->>f.key)::timestamptz IS DISTINCT FROM (f.value->>1)::timestamptz
                ELSE to_jsonb(NEW)->>f.key IS DISTINCT FROM f.value->>1 END
        )
    THEN
        RAISE EXCEPTION 'A subject keeps its accession, animal and the copy taken at receipt. '
            'Only details named in an amendment can change.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM reports_check_impact(case_id, NULLIF(item, 'accession')::bigint,
        to_jsonb(OLD), to_jsonb(NEW), instruction_id);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_detail_scope BEFORE INSERT OR UPDATE ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION reports_detail_scope();
CREATE TRIGGER reports_detail_scope BEFORE UPDATE ON accessions_accession
    FOR EACH ROW EXECUTE FUNCTION reports_detail_scope();

CREATE FUNCTION reports_verify_instruction(instruction reports_amendment, releasing boolean)
RETURNS void AS $$
DECLARE
    case_id bigint;
BEGIN
    SELECT accession_id INTO case_id FROM reports_reportversion WHERE id = instruction.base_id;
    PERFORM reports_verify_details(case_id, instruction.details, 1);
    IF instruction.target_count IS DISTINCT FROM (
        SELECT count(*) FROM reports_amendmenttarget WHERE amendment_id = instruction.id
    ) OR EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN accessions_orderedtest o ON o.id = p.order_id
        JOIN results_resultrevision v ON v.id = t.original_id
        WHERE t.amendment_id = instruction.id AND (
            (t.rejudged AND NOT EXISTS (
                SELECT FROM results_resultrevision a WHERE a.result_id = v.result_id
                    AND a.number = v.number + 1 AND a.changed_by_id = instruction.opened_by_id
            ))
            OR o.status NOT IN ('in_progress', 'complete', 'reviewed')
            OR (releasing AND o.status <> 'reviewed')
            OR (o.status IN ('reviewed','complete') AND reports_needs_correction(o.id))
            OR (o.status = 'reviewed' AND p.review_id = (
                SELECT id FROM results_review WHERE order_id = o.id ORDER BY number DESC LIMIT 1
            ))
        )
    ) THEN
        RAISE EXCEPTION 'An amendment reopens every named order and needs a correction and fresh review before release.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;
CREATE FUNCTION reports_instruction_complete() RETURNS trigger AS $$
BEGIN
    IF reports_amendment_open(NEW.id) THEN
        PERFORM reports_verify_instruction(NEW, false);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER reports_instruction_complete AFTER INSERT ON reports_amendment
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reports_instruction_complete();

CREATE FUNCTION reports_verify_release() RETURNS trigger AS $$
DECLARE
    instruction reports_amendment;
    base_code text;
    detail jsonb;
BEGIN
    PERFORM reports_amendment_isolation();
    PERFORM FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    SELECT m.* INTO instruction FROM reports_amendment m
        JOIN reports_reportversion b ON b.id = m.base_id
        WHERE b.accession_id = NEW.accession_id AND reports_amendment_open(m.id);
    IF NEW.amendment_id IS DISTINCT FROM instruction.id THEN
        RAISE EXCEPTION 'The next version must name the open amendment on this accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.content IS JSON OBJECT THEN
        detail := NEW.content::jsonb -> 'amendment';
    END IF;
    IF instruction.id IS NOT NULL THEN
        SELECT code INTO base_code FROM reports_reportversion
            WHERE id = instruction.base_id AND number = NEW.number - 1;
        IF base_code IS NULL OR detail->>'base' IS DISTINCT FROM base_code
            OR detail->'id' IS DISTINCT FROM to_jsonb(instruction.id)
            OR detail->>'reason' IS DISTINCT FROM instruction.reason
            OR jsonb_typeof(detail->'changes') IS DISTINCT FROM 'array'
            OR jsonb_array_length(detail->'changes') = 0
        THEN
            RAISE EXCEPTION 'An amended version names the replaced report, reason and changes.'
                USING ERRCODE = 'check_violation';
        END IF;
        PERFORM reports_verify_instruction(instruction, true);
    ELSIF detail IS NOT NULL THEN
        RAISE EXCEPTION 'Only an amended release names an amendment.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_verify_release BEFORE INSERT ON reports_reportversion
    FOR EACH ROW EXECUTE FUNCTION reports_verify_release();

-- A supervisor withdraws an open amendment only while nothing was corrected under it: no
-- detail named at opening and no new revision of a selected result. Hold the accession and
-- the reopened orders first, so a correction committed meanwhile is seen and refuses this.
CREATE FUNCTION reports_withdraw_amendment() RETURNS trigger AS $$
DECLARE
    instruction reports_amendment;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A withdrawal and its reason are kept as recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM reports_amendment_isolation();
    PERFORM FROM accessions_accession a
        JOIN reports_reportversion b ON b.accession_id = a.id
        JOIN reports_amendment m ON m.base_id = b.id
        WHERE m.id = NEW.amendment_id FOR UPDATE OF a;
    PERFORM FROM accessions_orderedtest o
        JOIN reports_reportedorder p ON p.order_id = o.id
        JOIN reports_amendmenttarget t ON t.reported_id = p.id
        WHERE t.amendment_id = NEW.amendment_id ORDER BY o.id FOR NO KEY UPDATE OF o;
    SELECT * INTO instruction FROM reports_amendment WHERE id = NEW.amendment_id FOR UPDATE;
    IF instruction.id IS NULL OR NOT reports_amendment_open(instruction.id) THEN
        RAISE EXCEPTION 'Only an open amendment can be withdrawn.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF instruction.details IS DISTINCT FROM '{}'::jsonb
        OR instruction.target_count IS DISTINCT FROM (
            SELECT count(*) FROM reports_amendmenttarget WHERE amendment_id = instruction.id
        )
        OR EXISTS (
            SELECT FROM reports_amendmenttarget t
            JOIN reports_reportedorder p ON p.id = t.reported_id
            JOIN accessions_orderedtest o ON o.id = p.order_id
            JOIN results_resultrevision v ON v.id = t.original_id
            JOIN results_result r ON r.id = v.result_id
            WHERE t.amendment_id = instruction.id AND (
                t.rejudged OR r.revision <> v.number OR o.status <> 'in_progress'
                OR p.review_id IS DISTINCT FROM (
                    SELECT id FROM results_review WHERE order_id = o.id
                    ORDER BY number DESC LIMIT 1
                )
            )
        )
    THEN
        RAISE EXCEPTION 'Something was corrected under this amendment. Complete and release it '
            'instead of withdrawing it.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_withdraw_amendment
    BEFORE INSERT OR UPDATE OR DELETE ON reports_amendmentwithdrawal
    FOR EACH ROW EXECUTE FUNCTION reports_withdraw_amendment();

-- The same transaction returns every reopened order to its review, unless a later amendment
-- holds it open again.
CREATE FUNCTION reports_withdrawal_restored() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN accessions_orderedtest o ON o.id = p.order_id
        WHERE t.amendment_id = NEW.amendment_id AND o.status <> 'reviewed'
        AND NOT EXISTS (
            SELECT FROM reports_amendmenttarget h
            JOIN reports_reportedorder q ON q.id = h.reported_id
            WHERE q.order_id = o.id AND reports_amendment_open(h.amendment_id)
        )
    ) THEN
        RAISE EXCEPTION 'A withdrawn amendment returns each reopened order to its review.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER reports_withdrawal_restored AFTER INSERT ON reports_amendmentwithdrawal
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reports_withdrawal_restored();
"""

DROP = """
DROP TRIGGER reports_withdrawal_restored ON reports_amendmentwithdrawal;
DROP FUNCTION reports_withdrawal_restored();
DROP TRIGGER reports_withdraw_amendment ON reports_amendmentwithdrawal;
DROP FUNCTION reports_withdraw_amendment();
DROP TRIGGER reports_verify_release ON reports_reportversion;
DROP FUNCTION reports_verify_release();
DROP TRIGGER reports_instruction_complete ON reports_amendment;
DROP FUNCTION reports_instruction_complete();
DROP FUNCTION reports_verify_instruction(reports_amendment, boolean);
DROP TRIGGER reports_detail_scope ON accessions_accession;
DROP TRIGGER reports_detail_scope ON accessions_subject;
DROP FUNCTION reports_detail_scope();
DROP FUNCTION reports_check_impact(bigint, bigint, jsonb, jsonb, bigint);
DROP FUNCTION reports_age_on(jsonb, date);
DROP TRIGGER accessions_subject_rules ON accessions_subject;
CREATE TRIGGER accessions_subject_rules BEFORE INSERT OR UPDATE ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION accessions_subject_rules();
DROP TRIGGER reports_selected_lines ON results_ordercomment;
DROP TRIGGER reports_selected_lines ON results_resultrevision;
DROP TRIGGER reports_selected_lines ON results_result;
DROP FUNCTION reports_selected_lines();
DROP TRIGGER reports_correction_required ON accessions_orderedtest;
DROP FUNCTION reports_correction_required();
DROP TRIGGER reports_restore_order ON accessions_orderedtest;
DROP FUNCTION reports_restore_order();
DROP TRIGGER reports_reopen_order ON accessions_orderedtest;
DROP FUNCTION reports_reopen_order();
DROP TRIGGER reports_review_at_insert ON accessions_orderedtest;
DROP TRIGGER results_order_review_state ON accessions_orderedtest;
CREATE TRIGGER results_order_review_state BEFORE INSERT OR UPDATE ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION results_order_review_state();
CREATE OR REPLACE FUNCTION results_review_moves_its_order() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF EXISTS (
        SELECT FROM results_review WHERE order_id = NEW.order_id AND number > NEW.number
    ) THEN
        RETURN NULL;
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
DROP TRIGGER reports_name_target ON reports_amendmenttarget;
DROP FUNCTION reports_name_target();
DROP TRIGGER reports_open_amendment ON reports_amendment;
DROP FUNCTION reports_open_amendment();
DROP FUNCTION reports_verify_details(bigint, jsonb, integer);
DROP FUNCTION reports_needs_correction(bigint);
DROP FUNCTION reports_amendment_open(bigint);
DROP FUNCTION reports_amendment_isolation();
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE reports_amendment, reports_amendmenttarget, reports_amendmentwithdrawal,
        reports_reportversion IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM reports_amendment)
        OR EXISTS (SELECT FROM reports_amendmenttarget)
        OR EXISTS (SELECT FROM reports_amendmentwithdrawal)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'reports.amendment%')
    THEN
        RAISE EXCEPTION 'Amendment records or their history exist. Keep the rules and run '
            '"manage.py migrate" to restore any unapplied migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
