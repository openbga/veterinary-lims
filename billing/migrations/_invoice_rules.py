"""Preserve issued work, including against charge writers from the preceding release."""

CREATE = """
ALTER TABLE billing_invoice ALTER COLUMN total TYPE numeric, ADD CHECK (scale(total) <= 2);
ALTER TABLE billing_invoiceline ALTER COLUMN amount TYPE numeric, ADD CHECK (scale(amount) <= 2);
CREATE TRIGGER billing_keep BEFORE UPDATE OR DELETE ON billing_invoice
    FOR EACH ROW EXECUTE FUNCTION billing_keep();
CREATE TRIGGER billing_keep BEFORE UPDATE OR DELETE ON billing_invoiceline
    FOR EACH ROW EXECUTE FUNCTION billing_keep();

-- Changes that can move a charge into or out of an invoice period take shared
-- payer locks. Issue takes the same lock exclusively before rereading the set,
-- including charges on accessions not present when the preview was drawn.
CREATE FUNCTION billing_hold_issue(payer bigint, credit boolean) RETURNS void AS $$
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Use READ COMMITTED to issue billing documents.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT credit THEN
        PERFORM pg_advisory_xact_lock(19575, (payer % 2147483647)::integer);
    END IF;
    -- A separate series for invoices and credit notes. Held even at number 1.
    PERFORM pg_advisory_xact_lock(19576, credit::integer);
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION billing_current_payer(line billing_charge) RETURNS bigint AS $$
    SELECT COALESCE((SELECT payer_id FROM billing_payerchange
        WHERE charge_id = line.id ORDER BY accession_revision DESC LIMIT 1), line.payer_id)
$$ LANGUAGE sql STABLE;

-- The older billing_effect trigger already holds the accession before this one.
CREATE FUNCTION billing_keep_issue() RETURNS trigger AS $$
DECLARE
    prior bigint;
    following bigint;
    bucket integer;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Use READ COMMITTED to change charges.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT billing_current_payer(c) INTO prior FROM billing_charge c WHERE c.id = NEW.charge_id;
    IF TG_TABLE_NAME = 'billing_payerchange' THEN
        following := NEW.payer_id;
    END IF;
    FOR bucket IN SELECT DISTINCT (id % 2147483647)::integer
        FROM unnest(ARRAY[prior, following]) id WHERE id IS NOT NULL ORDER BY 1
    LOOP
        PERFORM pg_advisory_xact_lock_shared(19575, bucket);
    END LOOP;
    IF EXISTS (SELECT FROM billing_invoiceline
               WHERE charge_id = NEW.charge_id AND original_id IS NULL) THEN
        RAISE EXCEPTION 'An issued charge cannot change payer or be reversed. Use a credit note.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_keep_issue BEFORE INSERT ON billing_payerchange
    FOR EACH ROW EXECUTE FUNCTION billing_keep_issue();
CREATE TRIGGER billing_keep_issue BEFORE INSERT ON billing_readiness
    FOR EACH ROW EXECUTE FUNCTION billing_keep_issue();
CREATE TRIGGER billing_keep_issue BEFORE INSERT ON billing_reversal
    FOR EACH ROW EXECUTE FUNCTION billing_keep_issue();

CREATE FUNCTION billing_address(l1 text, l2 text, city text, state text, zip text)
    RETURNS text[] AS $$
    SELECT array_remove(ARRAY[l1, l2, concat_ws(' ',
        nullif(city || CASE WHEN city <> '' AND state <> '' THEN ',' ELSE '' END, ''),
        nullif(state, ''), nullif(zip, ''))], '')
$$ LANGUAGE sql;

CREATE FUNCTION billing_document() RETURNS trigger AS $$
DECLARE
    prior record;
    base record;
    credit boolean := NEW.kind = 'credit';
    expected text;
BEGIN
    IF credit THEN
        SELECT id, kind, issued_at, payer_id, payer_name, payer_address, payer_account,
               laboratory_name, laboratory_address, laboratory_phone, laboratory_email,
               ready_from, ready_to, zone, currency, total
        INTO base FROM billing_invoice WHERE id = NEW.original_id FOR NO KEY UPDATE;
    END IF;
    PERFORM billing_hold_issue(NEW.payer_id, credit);
    SELECT number, issued_at INTO prior FROM billing_invoice
        WHERE kind = NEW.kind ORDER BY number DESC LIMIT 1;
    expected := CASE WHEN credit THEN 'CN-' ELSE 'INV-' END
        || lpad(NEW.number::text, greatest(6, length(NEW.number::text)), '0');
    IF NEW.number <> COALESCE(prior.number, 0) + 1 OR NEW.code <> expected
       OR NEW.issued_at < prior.issued_at
       OR NEW.issued_on <> (NEW.issued_at AT TIME ZONE NEW.zone)::date THEN
        RAISE EXCEPTION 'Keep consecutive numbers and issue dates.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.issued_by_name IS DISTINCT FROM (
        SELECT COALESCE(NULLIF(btrim(first_name || ' ' || last_name, ' '), ''), username)
            FROM accounts_user WHERE id = NEW.issued_by_id
    ) OR NEW.pdf_size <> octet_length(NEW.pdf) OR substring(NEW.pdf FROM 1 FOR 5) <> '%PDF-'::bytea
      OR NEW.pdf_sha256 <> encode(sha256(NEW.pdf), 'hex') THEN
        RAISE EXCEPTION 'Keep the issuing name and the PDF with its checksum.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF credit THEN
        IF base.kind IS DISTINCT FROM 'invoice' OR NEW.issued_at < base.issued_at
           OR (NEW.payer_id, NEW.payer_name, NEW.payer_address, NEW.payer_account,
               NEW.laboratory_name, NEW.laboratory_address, NEW.laboratory_phone,
               NEW.laboratory_email, NEW.ready_from, NEW.ready_to, NEW.currency)
           IS DISTINCT FROM
              (base.payer_id, base.payer_name, base.payer_address, base.payer_account,
               base.laboratory_name, base.laboratory_address, base.laboratory_phone,
               base.laboratory_email, base.ready_from, base.ready_to, base.currency)
           OR base.total + NEW.total + COALESCE((SELECT sum(total) FROM billing_invoice
                                                  WHERE original_id = base.id), 0) < 0 THEN
            RAISE EXCEPTION 'Keep the original invoice details and credit only up to its total.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        IF NOT EXISTS (SELECT FROM clients_client c WHERE c.id = NEW.payer_id
           AND (c.name, c.account_number, billing_address(c.address_line1, c.address_line2,
               c.city, c.state, c.postal_code))
           = (NEW.payer_name, NEW.payer_account, NEW.payer_address::text[]))
           OR NOT EXISTS (SELECT FROM core_lab l WHERE l.id = 1
           AND (l.name, l.phone, l.email, billing_address(l.address_line1, l.address_line2,
               l.city, l.state, l.postal_code))
           = (NEW.laboratory_name, NEW.laboratory_phone, NEW.laboratory_email,
               NEW.laboratory_address::text[])) THEN
            RAISE EXCEPTION 'Keep the issuer and bill-to organization at issue.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.line_count <> (
            SELECT count(*) FROM billing_readiness r JOIN billing_charge c ON c.id = r.charge_id
            WHERE (r.recorded_at AT TIME ZONE NEW.zone)::date BETWEEN NEW.ready_from AND NEW.ready_to
              AND billing_current_payer(c) = NEW.payer_id
              AND NOT EXISTS (SELECT FROM billing_reversal WHERE charge_id = c.id)
              AND NOT EXISTS (SELECT FROM billing_invoiceline
                              WHERE charge_id = c.id AND original_id IS NULL)
        ) THEN
            RAISE EXCEPTION 'Include every unissued charge ready for this payer and period.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_document BEFORE INSERT ON billing_invoice
    FOR EACH ROW EXECUTE FUNCTION billing_document();

CREATE FUNCTION billing_document_line() RETURNS trigger AS $$
DECLARE
    doc record;
    origin billing_invoiceline;
BEGIN
    SELECT line_count, kind, original_id, payer_id, currency, ready_from, ready_to, issued_at, zone
        INTO doc FROM billing_invoice WHERE id = NEW.document_id;
    IF doc.kind IS NULL OR NEW.position > doc.line_count THEN
        RAISE EXCEPTION 'No additions to an issued document.' USING ERRCODE = 'check_violation';
    END IF;
    IF doc.kind = 'credit' THEN
        SELECT * INTO origin FROM billing_invoiceline WHERE id = NEW.original_id;
        IF origin.document_id IS DISTINCT FROM doc.original_id
           OR (NEW.charge_id, NEW.accession_id, NEW.accession_number, NEW.kind,
               NEW.description, NEW.charged_on, NEW.ready_on)
           IS DISTINCT FROM
              (origin.charge_id, origin.accession_id, origin.accession_number, origin.kind,
               origin.description, origin.charged_on, origin.ready_on)
           OR origin.amount + NEW.amount + COALESCE((SELECT sum(amount) FROM billing_invoiceline
                                                     WHERE original_id = origin.id), 0) < 0 THEN
            RAISE EXCEPTION 'Credit only the remaining amount of the original line.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.original_id IS NOT NULL OR NOT EXISTS (
        SELECT FROM billing_charge c
        JOIN billing_readiness r ON r.charge_id = c.id
        JOIN accessions_accession a ON a.id = c.accession_id
        LEFT JOIN billing_assignedprice p ON p.charge_id = c.id
        WHERE c.id = NEW.charge_id AND billing_current_payer(c) = doc.payer_id
           AND NOT EXISTS (SELECT FROM billing_reversal WHERE charge_id = c.id)
           AND NEW.ready_on BETWEEN doc.ready_from AND doc.ready_to
           AND doc.issued_at >= greatest(r.recorded_at, c.recorded_at, p.recorded_at,
               (SELECT max(recorded_at) FROM billing_payerchange WHERE charge_id = c.id))
           AND (NEW.accession_id, NEW.accession_number, NEW.kind, NEW.description,
                NEW.charged_on, NEW.ready_on, NEW.amount, doc.currency)
              = (a.id, a.number, c.kind, c.description, (c.recorded_at AT TIME ZONE doc.zone)::date,
                 (r.recorded_at AT TIME ZONE doc.zone)::date, COALESCE(p.amount, c.amount),
                 COALESCE(p.currency, c.currency))
    ) THEN
        RAISE EXCEPTION 'Keep the exact ready charge on the invoice.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_document_line BEFORE INSERT ON billing_invoiceline
    FOR EACH ROW EXECUTE FUNCTION billing_document_line();

-- Positions are positive and unique within the sealed count. Once complete,
-- no later line can fit. Check the signed sum only once per document.
CREATE FUNCTION billing_seal_document() RETURNS trigger AS $$
BEGIN
    IF NOT (SELECT count(*) = NEW.line_count AND sum(amount) = NEW.total
            FROM billing_invoiceline WHERE document_id = NEW.id) THEN
        RAISE EXCEPTION 'Keep the complete document and exact total.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER billing_seal_document AFTER INSERT ON billing_invoice
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION billing_seal_document();
"""

DROP = """
LOCK TABLE billing_invoice, billing_invoiceline IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM billing_invoice) OR EXISTS (SELECT FROM billing_invoiceline)
       OR EXISTS (SELECT FROM core_auditevent WHERE object_type IN ('billing.invoice','billing.invoiceline'))
       OR EXISTS (SELECT FROM core_accessrecord WHERE object_type = 'billing.invoice') THEN
        RAISE EXCEPTION 'Keep issued invoices, credit notes and history. Run manage.py migrate to restore the schema.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER billing_seal_document ON billing_invoice;
DROP TRIGGER billing_document_line ON billing_invoiceline;
DROP TRIGGER billing_document ON billing_invoice;
DROP TRIGGER billing_keep_issue ON billing_payerchange;
DROP TRIGGER billing_keep_issue ON billing_readiness;
DROP TRIGGER billing_keep_issue ON billing_reversal;
DROP TRIGGER billing_keep ON billing_invoice;
DROP TRIGGER billing_keep ON billing_invoiceline;
DROP FUNCTION billing_seal_document();
DROP FUNCTION billing_document_line();
DROP FUNCTION billing_document();
DROP FUNCTION billing_address(text,text,text,text,text);
DROP FUNCTION billing_keep_issue();
DROP FUNCTION billing_current_payer(billing_charge);
DROP FUNCTION billing_hold_issue(bigint,boolean);
"""
