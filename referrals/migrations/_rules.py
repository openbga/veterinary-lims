"""Referral integrity at the same order lock as results and review.

A referral revision cannot lose its file. A result revision and a review receive
their source automatically even when a different writer creates the underlying row.
The older amendment rule still decides all ordinary value corrections.
"""

CREATE = r"""
CREATE FUNCTION referrals_register_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (NEW.id, NEW.code, NEW.revision)
        IS DISTINCT FROM (OLD.id, OLD.code, OLD.revision + 1) THEN
        RAISE EXCEPTION 'Keep the laboratory, its code and each revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_register_guard BEFORE UPDATE OR DELETE ON referrals_laboratory
    FOR EACH ROW EXECUTE FUNCTION referrals_register_guard();

CREATE FUNCTION referrals_history() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' OR pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'Referral history is kept as recorded.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_immutable BEFORE UPDATE OR DELETE ON referrals_referral
    FOR EACH ROW EXECUTE FUNCTION referrals_history();
CREATE TRIGGER referrals_result_source BEFORE INSERT OR UPDATE OR DELETE ON referrals_resultsource
    FOR EACH ROW EXECUTE FUNCTION referrals_history();
CREATE TRIGGER referrals_review_source BEFORE INSERT OR UPDATE OR DELETE ON referrals_reviewsource
    FOR EACH ROW EXECUTE FUNCTION referrals_history();

CREATE FUNCTION referrals_record() RETURNS trigger AS $$
DECLARE
    previous referrals_referral;
    held record;
    selected referrals_laboratory;
    correction boolean;
BEGIN
    PERFORM reports_amendment_isolation();
    SELECT o.status, a.status AS accession_status INTO held FROM accessions_orderedtest o
        JOIN accessions_accession a ON a.id = o.accession_id
        WHERE o.id = NEW.order_id FOR NO KEY UPDATE OF o;
    SELECT * INTO previous FROM referrals_referral WHERE order_id = NEW.order_id
        ORDER BY number DESC LIMIT 1;
    IF held.status IN ('reviewed', 'cancelled') OR held.accession_status = 'cancelled'
        OR NEW.number <> COALESCE(previous.number, 0) + 1
        OR NEW.referred_at IS DISTINCT FROM COALESCE(previous.referred_at, NEW.recorded_at)
        OR (previous.id IS NULL AND (NEW.shipped_on IS NOT NULL OR held.status <> 'ordered'
            OR EXISTS (SELECT FROM results_result WHERE order_id = NEW.order_id)))
        OR (previous.shipped_on IS NOT NULL AND NEW.shipped_on IS NULL)
        OR (previous.received_on IS NOT NULL AND NEW.received_on IS NULL)
        OR (NEW.received_on IS NOT NULL AND previous.shipped_on IS NULL)
        OR (NEW.received_on IS NOT NULL AND previous.received_on IS NULL AND
            (NEW.shipped_on, NEW.tracking_number, NEW.laboratory_id, NEW.laboratory_name)
            IS DISTINCT FROM (previous.shipped_on, previous.tracking_number,
                                  previous.laboratory_id, previous.laboratory_name))
    THEN
        RAISE EXCEPTION 'Keep the order, referral sequence, shipment and receipt.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.laboratory_id, NEW.laboratory_name) IS DISTINCT FROM
       (previous.laboratory_id, previous.laboratory_name) THEN
        SELECT * INTO selected FROM referrals_laboratory WHERE id = NEW.laboratory_id FOR SHARE;
        IF selected.is_active IS NOT TRUE OR selected.name IS DISTINCT FROM NEW.laboratory_name THEN
            RAISE EXCEPTION 'Choose an active laboratory as it is named now.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    correction := previous.id IS NOT NULL AND (
        previous.received_on IS NOT NULL OR
        (NEW.shipped_on IS NOT DISTINCT FROM previous.shipped_on AND NEW.received_on IS NULL) OR
        (previous.shipped_on IS NOT NULL AND NEW.shipped_on <> previous.shipped_on) OR
        (NEW.laboratory_id, NEW.laboratory_name) IS DISTINCT FROM
            (previous.laboratory_id, previous.laboratory_name)
    );
    IF correction IS DISTINCT FROM (NEW.reason ~ '[^\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000]') THEN
        RAISE EXCEPTION 'A referral correction keeps its reason.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_record BEFORE INSERT ON referrals_referral
    FOR EACH ROW EXECUTE FUNCTION referrals_record();

CREATE UNIQUE INDEX referrals_one_report ON attachments_attachment(owner_id)
    WHERE owner_type = 'referrals.referral';
CREATE FUNCTION referrals_file() RETURNS trigger AS $$
DECLARE
    source referrals_referral;
BEGIN
    SELECT * INTO source FROM referrals_referral WHERE id = NEW.owner_id::bigint;
    IF source.id::text IS DISTINCT FROM NEW.owner_id OR source.received_on IS NULL
        OR source.recorded_by_id <> NEW.uploaded_by_id
        OR (TG_OP = 'INSERT' AND NEW.withdrawn_at IS NOT NULL)
        OR (TG_OP = 'UPDATE' AND (
            EXISTS (SELECT FROM accessions_orderedtest o
                JOIN accessions_accession a ON a.id = o.accession_id
                WHERE o.id = source.order_id AND
                    (o.status IN ('reviewed', 'cancelled') OR a.status = 'cancelled')
                FOR NO KEY UPDATE OF o)
            OR EXISTS (SELECT FROM referrals_referral
                WHERE order_id = source.order_id AND number > source.number)
        ))
    THEN
        RAISE EXCEPTION 'A returned report belongs to its receipt. Reviewed evidence is locked.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_file BEFORE INSERT OR UPDATE ON attachments_attachment
    FOR EACH ROW WHEN (NEW.owner_type = 'referrals.referral') EXECUTE FUNCTION referrals_file();

CREATE FUNCTION referrals_receipt_file() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM attachments_attachment a
        JOIN attachments_attachmentblob b ON b.attachment_id = a.id
        WHERE a.owner_type = 'referrals.referral' AND a.owner_id = NEW.id::text
          AND a.size = octet_length(b.data) AND a.sha256 = encode(sha256(b.data), 'hex')
    ) THEN
        RAISE EXCEPTION 'Record the report with its receipt.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER referrals_receipt_file AFTER INSERT ON referrals_referral
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.received_on IS NOT NULL) EXECUTE FUNCTION referrals_receipt_file();

CREATE FUNCTION referrals_bind_source() RETURNS trigger AS $$
DECLARE
    test_id bigint;
    source_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'results_resultrevision' THEN
        SELECT order_id INTO test_id FROM results_result WHERE id = NEW.result_id;
    ELSE
        test_id := NEW.order_id;
    END IF;
    -- The results app's BEFORE triggers hold this order and require READ COMMITTED.
    SELECT id INTO source_key FROM referrals_referral WHERE order_id = test_id
        ORDER BY number DESC LIMIT 1;
    IF source_key IS NULL THEN RETURN NEW; END IF;
    PERFORM id FROM attachments_attachment
        WHERE owner_type = 'referrals.referral' AND owner_id = source_key::text
        AND withdrawn_at IS NULL FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A referred order needs a current source report.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'results_resultrevision' THEN
        INSERT INTO referrals_resultsource (revision_id, source_id) VALUES (NEW.id, source_key);
    ELSE
        IF EXISTS (
            SELECT FROM results_result r
            JOIN results_resultrevision v ON v.result_id = r.id AND v.number = r.revision
            LEFT JOIN referrals_resultsource s ON s.revision_id = v.id
            WHERE r.order_id = test_id AND s.source_id IS DISTINCT FROM source_key
        ) THEN
            RAISE EXCEPTION 'Check every saved result against the current report.'
                USING ERRCODE = 'check_violation';
        END IF;
        INSERT INTO referrals_reviewsource (review_id, source_id) VALUES (NEW.id, source_key);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_bind_source AFTER INSERT ON results_resultrevision
    FOR EACH ROW EXECUTE FUNCTION referrals_bind_source();
CREATE TRIGGER referrals_bind_source AFTER INSERT ON results_review
    FOR EACH ROW EXECUTE FUNCTION referrals_bind_source();

-- A different source on a selected result counts as a correction, even if the
-- confirmed value is the same. Changing back to an identical source does not.
CREATE FUNCTION referrals_source_changed(original_id bigint, current_id bigint) RETURNS boolean AS $$
    SELECT EXISTS (
        SELECT FROM referrals_resultsource a
        JOIN referrals_resultsource b ON b.revision_id = current_id AND b.source_id <> a.source_id
        JOIN referrals_referral s ON s.id = a.source_id
        JOIN referrals_referral t ON t.id = b.source_id
        JOIN attachments_attachment x ON x.owner_type = 'referrals.referral' AND x.owner_id = s.id::text
        JOIN attachments_attachment y ON y.owner_type = 'referrals.referral' AND y.owner_id = t.id::text
        WHERE a.revision_id = original_id
            AND (s.laboratory_id, s.laboratory_name, s.shipped_on, s.tracking_number,
                 s.outside_accession, s.received_on, x.sha256)
                IS DISTINCT FROM
                (t.laboratory_id, t.laboratory_name, t.shipped_on, t.tracking_number,
                 t.outside_accession, t.received_on, y.sha256)
    )
$$ LANGUAGE sql STABLE;
ALTER FUNCTION reports_needs_correction(bigint) RENAME TO reports_needs_value_correction;
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT reports_needs_value_correction(test_id) AND NOT EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN results_resultrevision v ON v.id = t.original_id
        JOIN results_result r ON r.id = v.result_id
        JOIN results_resultrevision n ON n.result_id = r.id AND n.number = r.revision
        WHERE p.order_id = test_id AND NOT EXISTS (
            SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id
        ) AND referrals_source_changed(v.id, n.id)
    )
$$ LANGUAGE sql STABLE;

CREATE FUNCTION referrals_printed_source() RETURNS trigger AS $$
DECLARE
    lab text;
    printed text;
BEGIN
    SELECT r.laboratory_name INTO lab FROM referrals_reviewsource s
        JOIN referrals_referral r ON r.id = s.source_id WHERE s.review_id = NEW.review_id;
    IF lab IS NOT NULL THEN
        SELECT item->>'performing_laboratory' INTO printed FROM reports_reportversion v,
            jsonb_array_elements(v.content::jsonb->'specimens') specimen,
            jsonb_array_elements(specimen->'tests') item
            WHERE v.id = NEW.version_id AND item->>'order' = NEW.order_id::text;
        IF printed IS DISTINCT FROM lab THEN
            RAISE EXCEPTION 'A reviewed referral names the performing laboratory.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER referrals_printed_source BEFORE INSERT ON reports_reportedorder
    FOR EACH ROW WHEN (NEW.review_id IS NOT NULL) EXECUTE FUNCTION referrals_printed_source();
"""

DROP = """
DROP TRIGGER referrals_printed_source ON reports_reportedorder;
DROP FUNCTION referrals_printed_source();
DROP FUNCTION reports_needs_correction(bigint);
ALTER FUNCTION reports_needs_value_correction(bigint) RENAME TO reports_needs_correction;
DROP FUNCTION referrals_source_changed(bigint,bigint);
DROP TRIGGER referrals_bind_source ON results_review;
DROP TRIGGER referrals_bind_source ON results_resultrevision;
DROP FUNCTION referrals_bind_source();
DROP TRIGGER referrals_receipt_file ON referrals_referral;
DROP FUNCTION referrals_receipt_file();
DROP TRIGGER referrals_file ON attachments_attachment;
DROP FUNCTION referrals_file();
DROP INDEX referrals_one_report;
DROP TRIGGER referrals_record ON referrals_referral;
DROP FUNCTION referrals_record();
DROP TRIGGER referrals_review_source ON referrals_reviewsource;
DROP TRIGGER referrals_result_source ON referrals_resultsource;
DROP TRIGGER referrals_immutable ON referrals_referral;
DROP FUNCTION referrals_history();
DROP TRIGGER referrals_register_guard ON referrals_laboratory;
DROP FUNCTION referrals_register_guard();
"""

GUARD = """
DO $$
BEGIN
    IF EXISTS (SELECT FROM referrals_laboratory)
        OR EXISTS (SELECT FROM referrals_referral)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'referrals.%') THEN
        RAISE EXCEPTION 'Keep the referral register and its history. Run manage.py migrate to restore the current schema.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
