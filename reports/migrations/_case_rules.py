"""Protect the current summary, frozen approval links and explicitly named corrections."""

from importlib import import_module

rules = import_module("reports.migrations.0006_culture_findings")
PREVIOUS = rules.CURRENT
if PREVIOUS.count(rules.COMPLETE) != 1:
    raise RuntimeError("Expected the report version rules from reports.0006.")
CURRENT = PREVIOUS.replace(
    rules.COMPLETE,
    rules.COMPLETE
    + """
        AND NOT EXISTS (
            SELECT FROM results_necropsycase c JOIN accessions_orderedtest o ON o.id = c.order_id
            WHERE o.accession_id = NEW.accession_id AND o.status = 'reviewed'
                AND results_case_approval(c.id) IS NULL
        )""",
)

CREATE = (
    CURRENT
    + """
CREATE FUNCTION reports_last_summary(test_id bigint) RETURNS bigint AS $$
    SELECT a.summary_id FROM reports_reportedorder p
        JOIN reports_reportversion v ON v.id = p.version_id
        JOIN results_caseapproval a ON a.id = p.case_approval_id
        WHERE p.order_id = test_id ORDER BY v.number DESC LIMIT 1
$$ LANGUAGE sql STABLE;

CREATE FUNCTION reports_amend_summary() RETURNS trigger AS $$
DECLARE
    previous bigint;
BEGIN
    SELECT reports_last_summary(order_id) INTO previous FROM results_necropsycase
        WHERE id = NEW.case_id;
    IF previous IS NOT NULL AND NOT EXISTS (
        SELECT FROM reports_amendment m
        WHERE m.case_summaries @> jsonb_build_array(previous)
        AND reports_amendment_open(m.id)
    ) THEN
        RAISE EXCEPTION 'Changing a released summary needs a named amendment.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_summary_scope BEFORE INSERT ON results_casesummary
    FOR EACH ROW EXECUTE FUNCTION reports_amend_summary();

CREATE FUNCTION reports_case_targets() RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.case_summaries) IS DISTINCT FROM 'array' OR
        jsonb_array_length(NEW.case_summaries) <> (
            SELECT count(*) FROM results_necropsycase c
            JOIN accessions_orderedtest o ON o.id = c.order_id
            JOIN reports_reportversion v ON v.accession_id = o.accession_id
            WHERE v.id = NEW.base_id AND reports_last_summary(o.id) IS NOT NULL
            AND NEW.case_summaries @> jsonb_build_array(reports_last_summary(o.id))
        )
    THEN
        RAISE EXCEPTION 'Choose only this accession''s last released summaries.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_verify_case_targets BEFORE INSERT ON reports_amendment
    FOR EACH ROW WHEN (NEW.case_summaries <> '[]'::jsonb)
    EXECUTE FUNCTION reports_case_targets();

-- A summary corrected under the amendment is a correction too: only a release closes it. Runs
-- after reports_withdraw_amendment (triggers fire in name order), which holds the accession that
-- every summary writer takes first.
CREATE FUNCTION reports_withdraw_case_summaries() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM reports_amendment m
        CROSS JOIN LATERAL jsonb_array_elements_text(m.case_summaries) AS named(id)
        JOIN results_casesummary s ON s.id = named.id::bigint
        WHERE m.id = NEW.amendment_id AND EXISTS (
            SELECT FROM results_casesummary later
            WHERE later.case_id = s.case_id AND later.number > s.number
        )
    ) THEN
        RAISE EXCEPTION 'Something was corrected under this amendment. Complete and release it '
            'instead of withdrawing it.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_withdraw_case_summaries BEFORE INSERT ON reports_amendmentwithdrawal
    FOR EACH ROW EXECUTE FUNCTION reports_withdraw_case_summaries();

CREATE FUNCTION reports_case_link() RETURNS trigger AS $$
DECLARE
    current_id bigint;
BEGIN
    SELECT results_case_approval(id) INTO current_id FROM results_necropsycase
        WHERE order_id = NEW.order_id;
    IF current_id IS DISTINCT FROM NEW.case_approval_id THEN
        RAISE EXCEPTION 'Report the current case sign-off.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_case_link BEFORE INSERT ON reports_reportedorder
    FOR EACH ROW EXECUTE FUNCTION reports_case_link();

CREATE FUNCTION reports_verify_cases() RETURNS trigger AS $$
DECLARE
    row record;
    printed jsonb;
    expected jsonb;
    target jsonb;
BEGIN
    IF NEW.amendment_id IS NOT NULL AND EXISTS (
        SELECT FROM reports_amendment m
            JOIN results_casesummary original ON m.case_summaries @> jsonb_build_array(original.id)
            LEFT JOIN results_caseapproval p ON p.id = results_case_approval(original.case_id)
            LEFT JOIN results_casesummary d ON d.id = p.summary_id
            WHERE m.id = NEW.amendment_id AND (d.id IS NULL OR d.text = original.text)
    ) THEN
        RAISE EXCEPTION 'A selected summary needs corrected text and a new approval.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT jsonb_agg(test -> 'order' ORDER BY test -> 'order') INTO printed
    FROM jsonb_array_elements(NEW.content::jsonb -> 'specimens') specimen,
        jsonb_array_elements(specimen -> 'tests') test WHERE test ? 'case';
    SELECT jsonb_agg(c.order_id ORDER BY c.order_id) INTO expected
    FROM results_necropsycase c JOIN accessions_orderedtest o ON o.id = c.order_id
        WHERE o.accession_id = NEW.accession_id AND o.status = 'reviewed';
    IF printed IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Release only reviewed cases of this accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    FOR row IN
        SELECT c.order_id, v.changed_at, r.value_text, a.id AS approval, d.id AS summary,
            d.text, s.signer_name, s.signed_at, latest.id AS review,
            gross.signer_name AS reviewed_by, gross.signed_at AS reviewed_at
        FROM results_necropsycase c JOIN accessions_orderedtest o ON o.id = c.order_id
            JOIN results_resultrevision v ON v.id = c.first_finding_id
            JOIN results_result r ON r.id = v.result_id
            JOIN LATERAL (
                SELECT id, sign_off_id FROM results_review WHERE order_id = o.id ORDER BY number DESC LIMIT 1
            ) latest ON true
            LEFT JOIN core_signoff gross ON gross.id = latest.sign_off_id
            LEFT JOIN results_caseapproval a ON a.id = results_case_approval(c.id)
            LEFT JOIN results_casesummary d ON d.id = a.summary_id
            LEFT JOIN core_signoff s ON s.id = a.sign_off_id
        WHERE o.accession_id = NEW.accession_id AND o.status = 'reviewed'
    LOOP
        SELECT test INTO target FROM jsonb_array_elements(NEW.content::jsonb -> 'specimens') specimen,
            jsonb_array_elements(specimen -> 'tests') test WHERE test -> 'order' = to_jsonb(row.order_id);
        IF row.reviewed_by IS NULL OR target ->> 'state' IS DISTINCT FROM 'reviewed'
            OR jsonb_array_length(target -> 'lines') IS DISTINCT FROM 1
            OR target -> 'signed_out' IS DISTINCT FROM 'true'::jsonb
            OR target ->> 'reviewed_by' IS DISTINCT FROM row.reviewed_by
            OR (target ->> 'reviewed_at')::timestamptz IS DISTINCT FROM date_trunc('second', row.reviewed_at)
            OR target #>> '{lines,0,value}' IS DISTINCT FROM row.value_text
            OR target #> '{case,review}' IS DISTINCT FROM to_jsonb(row.review)
            OR (target #>> '{case,first_recorded_at}')::timestamptz
                IS DISTINCT FROM date_trunc('second', row.changed_at)
            OR (target -> 'case') - ARRAY['first_recorded_at','review','summary'] <> '{}'::jsonb
            OR target #> '{case,summary}' IS DISTINCT FROM
                (CASE WHEN row.approval IS NULL THEN 'null'::jsonb ELSE jsonb_build_object(
                    'approval', row.approval, 'id', row.summary, 'text', row.text,
                    'signed_by', row.signer_name, 'signed_at', target #>> '{case,summary,signed_at}'
                ) END)
            OR (target #>> '{case,summary,signed_at}')::timestamptz
                IS DISTINCT FROM date_trunc('second', row.signed_at)
        THEN
            RAISE EXCEPTION 'Keep the exact approved findings and summary on the copy.'
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_verify_cases BEFORE INSERT ON reports_reportversion
    FOR EACH ROW EXECUTE FUNCTION reports_verify_cases();
"""
)

DROP = (
    PREVIOUS
    + """
DROP TRIGGER reports_verify_cases ON reports_reportversion;
DROP FUNCTION reports_verify_cases();
DROP TRIGGER reports_case_link ON reports_reportedorder;
DROP FUNCTION reports_case_link();
DROP TRIGGER reports_withdraw_case_summaries ON reports_amendmentwithdrawal;
DROP FUNCTION reports_withdraw_case_summaries();
DROP TRIGGER reports_verify_case_targets ON reports_amendment;
DROP FUNCTION reports_case_targets();
DROP TRIGGER results_summary_scope ON results_casesummary;
DROP FUNCTION reports_amend_summary();
DROP FUNCTION reports_last_summary(bigint);
"""
)
