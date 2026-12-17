"""Order file guards for 0010. No prior review, sign-off or attachment is rewritten."""

CREATE = """
-- Originals remain in attachments. Pin each clean rendition to its order and source.
CREATE FUNCTION results_file_owner() RETURNS trigger AS $$
DECLARE
    original record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'An order file is immutable.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT a.owner_type, a.owner_id, a.content_type, a.withdrawn_at,
           a.sha256, a.size, b.data INTO original
      FROM attachments_attachment a JOIN attachments_attachmentblob b ON b.attachment_id = a.id
      WHERE a.id = NEW.attachment_id FOR SHARE OF a;
    IF NOT FOUND OR original.owner_type <> 'accessions.orderedtest'
        OR original.owner_id <> NEW.order_id::text OR original.withdrawn_at IS NOT NULL
        OR original.size <> length(original.data)
        OR original.sha256 <> encode(sha256(original.data), 'hex')
        OR (original.content_type LIKE 'image/%') IS DISTINCT FROM (NEW.rendition IS NOT NULL)
        OR (NEW.rendition IS NOT NULL AND (
            NEW.sha256 <> encode(sha256(NEW.rendition), 'hex')
            OR length(NEW.rendition) NOT BETWEEN 1 AND 786432
            OR substring(NEW.rendition FROM 1 FOR 2) <> decode('ffd8', 'hex')
        ))
    THEN
        RAISE EXCEPTION 'Use the inspected original and print copy of this order.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_file_owner BEFORE INSERT OR UPDATE OR DELETE ON results_orderfile
    FOR EACH ROW EXECUTE FUNCTION results_file_owner();

-- Serialize all revision numbers on the same order as result entry and review.
CREATE FUNCTION results_file_revision() RETURNS trigger AS $$
DECLARE
    held record;
    previous results_orderfilerevision;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'File history is immutable.' USING ERRCODE = 'check_violation';
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Order files require READ COMMITTED.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT o.id, o.revision, o.status, a.status AS accession_status,
           f.rendition IS NOT NULL AS image, t.uploaded_by_id, t.withdrawn_at
      INTO held FROM results_orderfile f
      JOIN attachments_attachment t ON t.id = f.attachment_id
      JOIN accessions_orderedtest o ON o.id = f.order_id
      JOIN accessions_accession a ON a.id = o.accession_id
      WHERE f.attachment_id = NEW.file_id FOR NO KEY UPDATE OF o FOR SHARE OF a, t;
    IF NOT FOUND OR held.status IN ('reviewed', 'cancelled') OR held.accession_status = 'cancelled'
        OR held.withdrawn_at IS NOT NULL OR NEW.order_revision <> held.revision + 1
        OR held.image IS DISTINCT FROM (NEW.caption <> '')
        OR (held.status = 'complete' AND NEW.reason = '')
        OR EXISTS (SELECT FROM results_review WHERE order_id = held.id AND order_revision = held.revision)
    THEN
        RAISE EXCEPTION 'Only an open order takes a new file revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO previous FROM results_orderfilerevision
      WHERE file_id = NEW.file_id ORDER BY number DESC LIMIT 1;
    IF NEW.number <> COALESCE(previous.number, 0) + 1
       OR previous.withdrawn OR previous.order_revision >= NEW.order_revision
       OR (NEW.number = 1 AND NEW.changed_by_id <> held.uploaded_by_id)
       OR (NEW.withdrawn AND NEW.caption <> previous.caption)
       OR (NEW.number > 1 AND NOT NEW.withdrawn
           AND (NEW.caption, NEW.selected) = (previous.caption, previous.selected))
    THEN
        RAISE EXCEPTION 'Keep each file change in sequence, with a final withdrawal.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_file_revision BEFORE INSERT OR UPDATE OR DELETE ON results_orderfilerevision
    FOR EACH ROW EXECUTE FUNCTION results_file_revision();

-- An order attachment cannot be created or withdrawn through an unrelated write path.
CREATE FUNCTION results_file_link() RETURNS trigger AS $$
DECLARE
    key bigint;
BEGIN
    IF TG_TABLE_NAME = 'attachments_attachment' THEN
        key := NEW.id;
    ELSE
        key := NEW.file_id;
    END IF;
    IF NOT EXISTS (
        SELECT FROM results_orderfile f
          JOIN attachments_attachment a ON a.id = f.attachment_id
          JOIN accessions_orderedtest o ON o.id = f.order_id
          JOIN LATERAL (
              SELECT * FROM results_orderfilerevision WHERE file_id = key
              ORDER BY number DESC LIMIT 1
          ) r ON true
          WHERE f.attachment_id = key AND o.revision >= r.order_revision
          AND r.withdrawn = (a.withdrawn_at IS NOT NULL)
          AND (NOT r.withdrawn OR
              (a.withdrawn_by_id, a.withdrawal_reason) = (r.changed_by_id, r.reason))
    ) THEN
        RAISE EXCEPTION 'Keep the original file, its revision and withdrawal together.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_file_link AFTER INSERT OR UPDATE ON attachments_attachment
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.owner_type = 'accessions.orderedtest') EXECUTE FUNCTION results_file_link();
CREATE CONSTRAINT TRIGGER results_file_revision_link AFTER INSERT ON results_orderfilerevision
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION results_file_link();

-- Same ordered manifest as results.order_images. Neither the name nor the bytes
-- are sign-off facts. The caption and the checksums of both copies are.
CREATE FUNCTION results_image_manifest(test_id bigint) RETURNS jsonb AS $$
    SELECT jsonb_agg(jsonb_build_object(
        'file', f.attachment_id, 'revision', r.id, 'caption', r.caption,
        'sha256', f.sha256, 'source_sha256', a.sha256
    ) ORDER BY f.attachment_id)
    FROM results_orderfile f
    JOIN attachments_attachment a ON a.id = f.attachment_id
    JOIN LATERAL (
        SELECT * FROM results_orderfilerevision WHERE file_id = f.attachment_id
        ORDER BY number DESC LIMIT 1
    ) r ON true
    WHERE f.order_id = test_id AND r.selected
$$ LANGUAGE sql STABLE;

CREATE FUNCTION results_approved_images() RETURNS trigger AS $$
DECLARE
    expected jsonb;
    signed jsonb;
BEGIN
    PERFORM FROM accessions_orderedtest WHERE id = NEW.order_id FOR NO KEY UPDATE;
    expected := results_image_manifest(NEW.order_id);
    IF NEW.image_manifest IS DISTINCT FROM expected OR EXISTS (
        SELECT FROM results_orderfile f JOIN results_orderfilerevision r ON r.file_id = f.attachment_id
        WHERE f.order_id = NEW.order_id AND f.rendition IS NOT NULL AND r.changed_by_id = NEW.reviewed_by_id
    ) THEN
        RAISE EXCEPTION 'The exact selected images need independent review.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.sign_off_id IS NOT NULL THEN
        SELECT content::jsonb #> '{record,images}' INTO signed
            FROM core_signoff WHERE id = NEW.sign_off_id;
        IF COALESCE(signed, '[]'::jsonb) IS DISTINCT FROM COALESCE(expected, '[]'::jsonb) THEN
            RAISE EXCEPTION 'A sign-off must match the approved images.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_approved_images BEFORE INSERT ON results_review
    FOR EACH ROW EXECUTE FUNCTION results_approved_images();
"""

DROP = """
DROP TRIGGER results_approved_images ON results_review;
DROP FUNCTION results_approved_images();
DROP FUNCTION results_image_manifest(bigint);
DROP TRIGGER results_file_revision_link ON results_orderfilerevision;
DROP TRIGGER results_file_link ON attachments_attachment;
DROP FUNCTION results_file_link();
DROP TRIGGER results_file_revision ON results_orderfilerevision;
DROP FUNCTION results_file_revision();
DROP TRIGGER results_file_owner ON results_orderfile;
DROP FUNCTION results_file_owner();
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_orderfile, results_orderfilerevision, results_review IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_orderfile)
        OR EXISTS (SELECT FROM results_review WHERE image_manifest IS NOT NULL)
    THEN
        RAISE EXCEPTION 'results.0010_order_images cannot be unapplied while order files exist. '
            'Run "manage.py migrate" to restore later migrations.' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
