"""Extend independent sign-out to gross findings and bind summaries to section reviews."""

from importlib import import_module

# Carry forward every signature and transition check from the narrative approval rule.
PREVIOUS = (
    "CREATE OR REPLACE FUNCTION results_signout_rules()"
    + import_module("results.migrations.0009_narrative")
    .CREATE.split("CREATE FUNCTION results_signout_rules()")[1]
    .split("CREATE TRIGGER results_signout_rules")[0]
)
NARRATIVE = """held.test -> 'components' @> '[{"kind":"narrative"}]'::jsonb"""
if PREVIOUS.count(NARRATIVE) != 1:
    raise RuntimeError("Expected the narrative sign-out check from results.0009.")
CURRENT = PREVIOUS.replace(
    NARRATIVE,
    NARRATIVE + " OR EXISTS (SELECT FROM results_necropsycase WHERE order_id = approval.order_id)",
).replace(
    "IF jsonb_array_length(lines)",
    """IF (facts -> 'case') IS DISTINCT FROM (
        SELECT to_jsonb(c.id) FROM results_necropsycase c WHERE c.order_id = approval.order_id
    ) OR jsonb_array_length(lines)""",
)

CREATE = (
    CURRENT
    + """
CREATE FUNCTION results_case_history() RETURNS trigger AS $$
DECLARE
    previous record;
    linked bigint;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Keep every original case entry.' USING ERRCODE = 'check_violation';
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Cases require READ COMMITTED isolation.' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'results_necropsycase' THEN
        linked := NEW.order_id;
    ELSIF TG_TABLE_NAME = 'results_caseapproval' THEN
        SELECT c.order_id INTO linked FROM results_casesummary d
            JOIN results_necropsycase c ON c.id = d.case_id WHERE d.id = NEW.summary_id;
    ELSE
        SELECT order_id INTO linked FROM results_necropsycase WHERE id = NEW.case_id;
    END IF;
    -- A body's disposition is recorded even after its order or accession is cancelled.
    PERFORM FROM accessions_orderedtest o
        JOIN accessions_accession a ON a.id = o.accession_id
        WHERE o.id = linked AND (
            TG_TABLE_NAME = 'results_casedisposition'
            OR (a.status <> 'cancelled' AND o.status <> 'cancelled')
        )
        FOR UPDATE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A case requires a current order.' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'results_necropsycase' THEN
        IF NOT EXISTS (
            SELECT FROM accessions_orderedtest o
            JOIN accessions_specimen s ON s.id = o.specimen_id
            JOIN catalog_specimentype k ON k.id = s.specimen_type_id
            JOIN catalog_testrevision t ON t.id = o.test_revision_id
            JOIN results_result r ON r.order_id = o.id
            JOIN results_resultrevision v ON v.result_id = r.id
            WHERE o.id = NEW.order_id AND o.status = 'in_progress'
                AND s.parent_id IS NULL AND k.code = 'BODY'
                AND s.accession_id = o.accession_id AND v.id = NEW.first_finding_id
                AND v.number = 1 AND r.revision = 1 AND r.not_done_reason = ''
                AND r.kind = 'text' AND jsonb_array_length(t.content -> 'components') = 1
                AND NOT EXISTS (SELECT FROM results_review WHERE order_id = o.id)
        ) THEN
            RAISE EXCEPTION 'A case requires the first text finding on a received BODY order.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'results_caseapproval' THEN
        RETURN NEW;
    ELSIF TG_TABLE_NAME = 'results_casesummary' THEN
        SELECT number, text INTO previous FROM results_casesummary
            WHERE case_id = NEW.case_id ORDER BY number DESC LIMIT 1;
        IF NEW.number <> COALESCE(previous.number, 0) + 1 OR NEW.text = previous.text
           OR length(NEW.text) > 2000 OR length(NEW.reason) > 2000 THEN
            RAISE EXCEPTION 'Record one change per summary version.' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT number, disposition, date INTO previous FROM results_casedisposition
            WHERE case_id = NEW.case_id ORDER BY number DESC LIMIT 1;
        IF NEW.number <> COALESCE(previous.number, 0) + 1 OR length(NEW.reason) > 2000
           OR (NEW.disposition, NEW.date) = (previous.disposition, previous.date) THEN
            RAISE EXCEPTION 'Record one change per disposition version.' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_case_history BEFORE INSERT OR UPDATE OR DELETE ON results_necropsycase
    FOR EACH ROW EXECUTE FUNCTION results_case_history();
CREATE TRIGGER results_case_history BEFORE INSERT OR UPDATE OR DELETE ON results_casesummary
    FOR EACH ROW EXECUTE FUNCTION results_case_history();
CREATE TRIGGER results_case_history BEFORE INSERT OR UPDATE OR DELETE ON results_casedisposition
    FOR EACH ROW EXECUTE FUNCTION results_case_history();
CREATE TRIGGER results_case_history BEFORE INSERT OR UPDATE OR DELETE ON results_caseapproval
    FOR EACH ROW EXECUTE FUNCTION results_case_history();

CREATE FUNCTION results_keep_case_findings() RETURNS trigger AS $$
BEGIN
    IF EXISTS (SELECT FROM results_necropsycase WHERE order_id = NEW.order_id) THEN
        RAISE EXCEPTION 'A case keeps its gross findings.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_keep_case_findings BEFORE UPDATE ON results_result
    FOR EACH ROW WHEN (NEW.not_done_reason <> '') EXECUTE FUNCTION results_keep_case_findings();

-- The order itself, plus every other-section order on this body's own descendants.
-- Immutable review IDs identify both the result revisions and their image manifests.
CREATE FUNCTION results_case_reviews(case_key bigint) RETURNS jsonb AS $$
    WITH RECURSIVE root AS (
        SELECT o.id, o.accession_id, o.specimen_id, s.subject_id,
            t.content #> '{test,section,id}' AS section
        FROM results_necropsycase c JOIN accessions_orderedtest o ON o.id = c.order_id
        JOIN accessions_specimen s ON s.id = o.specimen_id
        JOIN catalog_testrevision t ON t.id = o.test_revision_id WHERE c.id = case_key
    ), family AS (
        SELECT specimen_id FROM root
        UNION ALL
        SELECT s.id FROM family f JOIN accessions_specimen s ON s.parent_id = f.specimen_id
            JOIN root ON s.subject_id = root.subject_id AND s.accession_id = root.accession_id
    )
    SELECT CASE WHEN bool_and(o.status = 'reviewed' AND latest.id IS NOT NULL
        AND latest.decision = 'accepted' AND (o.id <> root.id OR latest.sign_off_id IS NOT NULL)
        AND NOT EXISTS (SELECT FROM results_result r WHERE r.order_id = o.id AND
            r.kind = 'culture' AND r.findings @> '[{"identification":null}]'::jsonb))
        THEN jsonb_agg(jsonb_build_array(o.id, o.specimen_id, o.test_revision_id,
             t.content #> '{test,section,id}', latest.id) ORDER BY o.id) END
    FROM family f JOIN accessions_orderedtest o ON o.specimen_id = f.specimen_id
        JOIN root ON o.accession_id = root.accession_id
        JOIN catalog_testrevision t ON t.id = o.test_revision_id
        LEFT JOIN LATERAL (
            SELECT * FROM results_review WHERE order_id = o.id ORDER BY number DESC LIMIT 1
        ) latest ON true
    WHERE o.id = root.id OR (o.specimen_id <> root.specimen_id AND o.status <> 'cancelled'
        AND (t.content #> '{test,section,id}') <> root.section)
$$ LANGUAGE sql STABLE;

CREATE FUNCTION results_case_approval(case_key bigint) RETURNS bigint AS $$
    SELECT a.id FROM results_caseapproval a
        JOIN core_signoff s ON s.id = a.sign_off_id
        WHERE a.summary_id = (
            SELECT id FROM results_casesummary WHERE case_id = case_key ORDER BY number DESC LIMIT 1
        ) AND s.content::jsonb #> '{record,reviews}' = results_case_reviews(case_key)
        ORDER BY a.id DESC LIMIT 1
$$ LANGUAGE sql STABLE;

CREATE FUNCTION results_case_signature() RETURNS trigger AS $$
DECLARE
    signature core_signoff;
    facts jsonb;
    held record;
    expected jsonb;
BEGIN
    SELECT * INTO signature FROM core_signoff WHERE id = NEW.sign_off_id;
    SELECT d.*, c.order_id, c.first_finding_id, o.specimen_id, o.accession_id, o.revision,
        s.subject_id, s.revision AS specimen_revision, o.test_revision_id, a.revision AS accession_revision
    INTO held FROM results_casesummary d JOIN results_necropsycase c ON c.id = d.case_id
        JOIN accessions_orderedtest o ON o.id = c.order_id
        JOIN accessions_specimen s ON s.id = o.specimen_id
        JOIN accessions_accession a ON a.id = o.accession_id
        WHERE d.id = NEW.summary_id;
    facts := signature.content::jsonb -> 'record';
    expected := results_case_reviews(held.case_id);
    IF expected IS NULL OR results_case_approval(held.case_id) IS NOT NULL OR EXISTS (
        SELECT FROM results_casesummary
        WHERE case_id = held.case_id AND (number > held.number OR recorded_by_id = signature.signed_by_id)
    ) OR EXISTS (
        SELECT FROM results_resultrevision v JOIN results_result r ON r.id = v.result_id
        JOIN jsonb_array_elements(expected) e ON e -> 0 = to_jsonb(r.order_id)
        WHERE v.changed_by_id = signature.signed_by_id
    ) OR EXISTS (
        SELECT FROM results_orderfilerevision v JOIN results_orderfile f ON f.attachment_id = v.file_id
        JOIN jsonb_array_elements(expected) e ON e -> 0 = to_jsonb(f.order_id)
        WHERE f.rendition IS NOT NULL AND v.changed_by_id = signature.signed_by_id
    ) OR signature.record_type IS DISTINCT FROM 'results.casesummary'
      OR signature.meaning <> 'approved' OR signature.record_id <> NEW.summary_id
      OR signature.checksum <> encode(sha256(convert_to(signature.content, 'UTF8')), 'hex')
      OR signature.content::jsonb -> 'record_id' IS DISTINCT FROM to_jsonb(NEW.summary_id)
      OR signature.content::jsonb ->> 'record_type' IS DISTINCT FROM signature.record_type
      OR signature.content::jsonb ->> 'meaning' IS DISTINCT FROM signature.meaning
      OR signature.content::jsonb -> 'signer' IS DISTINCT FROM jsonb_build_object(
            'id', signature.signed_by_id, 'name', signature.signer_name,
            'username', signature.signer_username, 'roles', signature.signer_roles)
      OR signature.content::jsonb ->> 'signed_at' IS DISTINCT FROM
           to_char(signature.signed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00'
      OR facts -> 'reviews' IS DISTINCT FROM expected
      OR (facts @> jsonb_build_object(
            'summary', held.id, 'text', held.text, 'author', held.recorded_by_id,
            'case', held.case_id, 'first_finding', held.first_finding_id,
            'order', held.order_id, 'order_revision', held.revision,
            'subject', held.subject_id, 'specimen', held.specimen_id,
            'specimen_revision', held.specimen_revision, 'test_revision', held.test_revision_id,
            'accession', held.accession_id, 'accession_revision', held.accession_revision
      )) IS NOT TRUE
    THEN
        RAISE EXCEPTION 'A case requires independent approval of this summary and its current reviews.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_case_signature BEFORE INSERT ON results_caseapproval
    FOR EACH ROW EXECUTE FUNCTION results_case_signature();
"""
)

DROP = (
    PREVIOUS
    + """
DROP TRIGGER results_case_signature ON results_caseapproval;
DROP FUNCTION results_case_signature();
DROP FUNCTION results_case_approval(bigint);
DROP FUNCTION results_case_reviews(bigint);
DROP TRIGGER results_keep_case_findings ON results_result;
DROP FUNCTION results_keep_case_findings();
DROP TRIGGER results_case_history ON results_caseapproval;
DROP TRIGGER results_case_history ON results_casesummary;
DROP TRIGGER results_case_history ON results_casedisposition;
DROP TRIGGER results_case_history ON results_necropsycase;
DROP FUNCTION results_case_history();
"""
)

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_necropsycase IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_necropsycase)
       OR EXISTS (SELECT FROM core_auditevent WHERE object_type IN (
           'results.necropsycase', 'results.caseapproval', 'results.casesummary', 'results.casedisposition'
       )) THEN
        RAISE EXCEPTION 'Cases or their history exist. Run "manage.py migrate" to keep the case rules.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
