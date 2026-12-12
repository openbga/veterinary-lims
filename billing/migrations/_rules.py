"""Keep recorded amounts exact, close each list and placement, and retain their history."""

TABLES = (
    "pricelist",
    "price",
    "charge",
    "chargeorder",
    "assignedprice",
    "readiness",
    "reversal",
    "payerchange",
)

CREATE = (
    """
-- A scaled numeric rounds on assignment, before a CHECK can inspect the value.
-- Keep numeric unscaled and enforce the scale along with the model's amount bounds.
ALTER TABLE billing_price ALTER COLUMN amount TYPE numeric,
    ADD CHECK (scale(amount) <= 2);
ALTER TABLE billing_charge ALTER COLUMN amount TYPE numeric,
    ADD CHECK (scale(amount) <= 2);
ALTER TABLE billing_assignedprice ALTER COLUMN amount TYPE numeric,
    ADD CHECK (scale(amount) <= 2);

CREATE FUNCTION billing_keep() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Keep the original pricing and charge history.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
"""
    + "".join(
        f"""CREATE TRIGGER billing_keep BEFORE UPDATE OR DELETE ON billing_{table}
        FOR EACH ROW EXECUTE FUNCTION billing_keep();
"""
        for table in TABLES
    )
    + """
CREATE FUNCTION billing_publication() RETURNS trigger AS $$
DECLARE
    prior billing_pricelist;
BEGIN
    LOCK TABLE billing_pricelist IN SHARE ROW EXCLUSIVE MODE;
    SELECT * INTO prior FROM billing_pricelist ORDER BY number DESC LIMIT 1;
    IF NEW.number <> COALESCE(prior.number, 0) + 1
        OR NEW.currency <> prior.currency THEN
        RAISE EXCEPTION 'Keep the laboratory currency and next list number.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_publish BEFORE INSERT ON billing_pricelist
    FOR EACH ROW EXECUTE FUNCTION billing_publication();

-- Verify a new parent's final count once at commit. Check a batch of children
-- against the sealed size once per statement so a large price list is not
-- recounted once per catalog entry. No parent or child can change or disappear.
CREATE FUNCTION billing_complete() RETURNS trigger AS $$
DECLARE
    complete boolean;
BEGIN
    IF TG_TABLE_NAME = 'billing_pricelist' THEN
        SELECT NEW.entry_count = count(*) INTO complete
            FROM billing_price WHERE price_list_id = NEW.id;
    ELSE
        SELECT NEW.member_count = count(*) AND (NEW.member_count = 0 OR
            bool_or(order_id = NEW.source_order_id)) INTO complete
            FROM billing_chargeorder WHERE charge_id = NEW.id;
        IF complete AND NEW.kind = 'panel' THEN
            SELECT ARRAY(
                SELECT m.test_id FROM billing_chargeorder link
                    JOIN accessions_orderedtest m ON m.id = link.order_id
                WHERE link.charge_id = NEW.id ORDER BY m.test_id
            ) = ARRAY(
                SELECT (listed ->> 'id')::bigint FROM accessions_orderedtest o
                    JOIN catalog_panelrevision r ON r.id = o.panel_revision_id,
                    jsonb_array_elements(r.content -> 'tests') listed
                WHERE o.id = NEW.source_order_id ORDER BY (listed ->> 'id')::bigint
            ) INTO complete;
        END IF;
    END IF;
    IF complete IS NOT TRUE THEN
        RAISE EXCEPTION 'Keep the complete price list or ordered item together.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER billing_complete AFTER INSERT ON billing_pricelist
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION billing_complete();
CREATE CONSTRAINT TRIGGER billing_complete AFTER INSERT ON billing_charge
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION billing_complete();

CREATE FUNCTION billing_check_batch() RETURNS trigger AS $$
DECLARE
    exceeded boolean;
BEGIN
    IF TG_TABLE_NAME = 'billing_price' THEN
        SELECT EXISTS (
            SELECT FROM billing_pricelist p
             WHERE p.id IN (SELECT price_list_id FROM added)
               AND p.entry_count < (SELECT count(*) FROM billing_price WHERE price_list_id = p.id)
        ) INTO exceeded;
    ELSE
        SELECT EXISTS (
            SELECT FROM billing_charge c
             WHERE c.id IN (SELECT charge_id FROM added)
               AND c.member_count < (SELECT count(*) FROM billing_chargeorder WHERE charge_id = c.id)
        ) INTO exceeded;
    END IF;
    IF exceeded THEN
        RAISE EXCEPTION 'No additions to a complete price list or ordered item.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_check_batch AFTER INSERT ON billing_price
    REFERENCING NEW TABLE AS added FOR EACH STATEMENT EXECUTE FUNCTION billing_check_batch();
CREATE TRIGGER billing_check_batch AFTER INSERT ON billing_chargeorder
    REFERENCING NEW TABLE AS added FOR EACH STATEMENT EXECUTE FUNCTION billing_check_batch();

CREATE FUNCTION billing_charge_source() RETURNS trigger AS $$
DECLARE
    item billing_price;
    source accessions_orderedtest;
    money text;
    payer bigint;
    lab_zone text;
    current_list bigint;
BEGIN
    SELECT bill_to_id INTO payer FROM accessions_accession
        WHERE id = NEW.accession_id AND status <> 'cancelled' FOR NO KEY UPDATE;
    LOCK TABLE billing_pricelist IN SHARE MODE;
    SELECT currency INTO money FROM billing_pricelist ORDER BY number LIMIT 1;
    -- Clinical services supply the laboratory zone for this transaction. For an
    -- independent write use the installation's profile, never a request time zone.
    lab_zone := COALESCE(NULLIF(current_setting('billing.laboratory_zone', true), ''),
                         (SELECT timezone FROM core_lab WHERE id = 1), 'UTC');
    SELECT id INTO current_list FROM billing_pricelist
        WHERE effective_on <= (NEW.recorded_at AT TIME ZONE lab_zone)::date
        ORDER BY effective_on DESC, number DESC LIMIT 1;
    IF NEW.price_list_id IS DISTINCT FROM
        (CASE WHEN NEW.kind NOT IN ('manual', 'credit') THEN current_list END) THEN
        RAISE EXCEPTION 'Keep the list effective on the laboratory day of placement.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF payer IS DISTINCT FROM NEW.payer_id OR
        (NEW.currency <> '' AND NEW.currency IS DISTINCT FROM money) OR
        (NEW.price_list_id IS NOT NULL AND NEW.currency = '') THEN
        RAISE EXCEPTION 'Keep the bill-to organization and currency of this placement.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.source_order_id IS NOT NULL THEN
        SELECT * INTO source FROM accessions_orderedtest WHERE id = NEW.source_order_id;
        IF source.accession_id IS DISTINCT FROM NEW.accession_id
           OR source.ordered_by_id <> NEW.recorded_by_id OR source.ordered_at <> NEW.recorded_at
           OR (NEW.kind = 'stat' AND source.priority <> 'stat')
           OR (NEW.kind = 'test' AND source.panel_revision_id IS NOT NULL)
           OR (NEW.kind = 'panel' AND source.panel_revision_id IS NULL) THEN
            RAISE EXCEPTION 'Keep the order that caused the charge.' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.price_id IS NOT NULL THEN
        SELECT * INTO item FROM billing_price WHERE id = NEW.price_id;
        IF (NEW.kind, NEW.amount, NEW.price_list_id) IS DISTINCT FROM
           (item.kind, item.amount, item.price_list_id)
           OR (NEW.kind = 'test' AND source.test_id <> item.test_id)
           OR (NEW.kind = 'panel' AND item.panel_id IS DISTINCT FROM
               (SELECT panel_id FROM catalog_panelrevision WHERE id = source.panel_revision_id))
        THEN
            RAISE EXCEPTION 'Keep the source price.' USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.kind IN ('test','panel') AND EXISTS (
        SELECT FROM billing_price p WHERE p.price_list_id = current_list
        AND (p.test_id = source.test_id AND NEW.kind = 'test' OR
             p.panel_id = (SELECT panel_id FROM catalog_panelrevision
                           WHERE id = source.panel_revision_id) AND NEW.kind = 'panel')
    ) THEN
        RAISE EXCEPTION 'Keep the available price.' USING ERRCODE = 'check_violation';
    ELSIF NEW.amount IS NOT NULL AND NEW.kind NOT IN ('manual','credit') THEN
        RAISE EXCEPTION 'A priced item needs a source price.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind IN ('accession','stat') AND EXISTS (
        SELECT FROM billing_charge c WHERE c.kind = NEW.kind AND c.accession_id = NEW.accession_id
            AND NOT EXISTS (SELECT FROM billing_reversal r WHERE r.charge_id = c.id)
    ) THEN
        RAISE EXCEPTION 'Only one active surcharge of each kind.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_charge_source BEFORE INSERT ON billing_charge
    FOR EACH ROW EXECUTE FUNCTION billing_charge_source();

CREATE FUNCTION billing_member() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM billing_charge c
        JOIN accessions_orderedtest source ON source.id = c.source_order_id
        JOIN accessions_orderedtest member ON member.id = NEW.order_id
        WHERE c.id = NEW.charge_id AND c.kind IN ('test','panel')
          AND (member.specimen_id, member.ordered_at, member.ordered_by_id, member.panel_revision_id)
             IS NOT DISTINCT FROM
              (source.specimen_id, source.ordered_at, source.ordered_by_id, source.panel_revision_id)
    ) THEN
        RAISE EXCEPTION 'The order must belong to this placement.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER billing_member BEFORE INSERT ON billing_chargeorder
    FOR EACH ROW EXECUTE FUNCTION billing_member();

CREATE FUNCTION billing_effect() RETURNS trigger AS $$
DECLARE
    line billing_charge;
    held accessions_accession;
BEGIN
    SELECT * INTO line FROM billing_charge WHERE id = NEW.charge_id;
    SELECT * INTO held FROM accessions_accession WHERE id = line.accession_id FOR NO KEY UPDATE;
    IF line.id IS NULL OR EXISTS (SELECT FROM billing_reversal WHERE charge_id = line.id) THEN
        RAISE EXCEPTION 'This charge is unavailable.' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'billing_assignedprice' THEN
        IF line.amount IS NOT NULL OR NEW.currency IS DISTINCT FROM
            (SELECT currency FROM billing_pricelist ORDER BY number LIMIT 1) THEN
            RAISE EXCEPTION 'Assign a price only to an unpriced item in the laboratory currency.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'billing_payerchange' THEN
        IF (NEW.payer_id, NEW.accession_revision) IS DISTINCT FROM (held.bill_to_id, held.revision)
           OR NEW.payer_id = COALESCE((SELECT payer_id FROM billing_payerchange
               WHERE charge_id = line.id ORDER BY accession_revision DESC LIMIT 1), line.payer_id) THEN
            RAISE EXCEPTION 'Keep the bill-to correction.' USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'billing_reversal' THEN
        IF NEW.order_id IS NULL THEN
            IF held.status <> 'cancelled' THEN
                RAISE EXCEPTION 'This accession is still active.' USING ERRCODE = 'check_violation';
            END IF;
        ELSIF NOT EXISTS (SELECT FROM accessions_orderedtest
            WHERE id = NEW.order_id AND accession_id = held.id AND status = 'cancelled')
            OR (line.member_count > 0 AND NOT EXISTS (SELECT FROM billing_chargeorder
                 WHERE charge_id = line.id AND order_id = NEW.order_id))
            OR line.kind NOT IN ('test','panel','accession','stat')
            OR EXISTS (
                SELECT FROM accessions_orderedtest o WHERE o.accession_id = held.id
                AND o.status <> 'cancelled' AND (line.kind = 'accession'
                OR (line.kind = 'stat' AND o.priority = 'stat')
                OR EXISTS (SELECT FROM billing_chargeorder
                           WHERE charge_id = line.id AND order_id = o.id))
            ) THEN
            RAISE EXCEPTION 'Reverse only the last cancellation.' USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        IF (line.amount IS NULL AND NOT EXISTS (
                SELECT FROM billing_assignedprice WHERE charge_id = line.id))
            OR NOT EXISTS (SELECT FROM reports_reportversion
                WHERE id = NEW.version_id AND accession_id = held.id AND kind = 'final')
            OR EXISTS (
                SELECT FROM billing_chargeorder m LEFT JOIN reports_reportedorder r
                    ON r.order_id = m.order_id AND r.version_id = NEW.version_id
                WHERE m.charge_id = line.id AND (r.id IS NULL OR r.state = 'pending'))
            OR (line.member_count > 0 AND NOT EXISTS (
                SELECT FROM billing_chargeorder m JOIN reports_reportedorder r
                    ON r.order_id = m.order_id AND r.version_id = NEW.version_id
                WHERE m.charge_id = line.id AND r.state = 'reviewed'))
            OR (line.kind IN ('accession','stat') AND NOT EXISTS (
                SELECT FROM reports_reportedorder WHERE version_id = NEW.version_id
                    AND order_id = line.source_order_id))
        THEN
            RAISE EXCEPTION 'A priced charge needs a covering final report.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
    + "".join(
        f"""CREATE TRIGGER billing_effect BEFORE INSERT ON billing_{table}
        FOR EACH ROW EXECUTE FUNCTION billing_effect();
"""
        for table in ("payerchange", "assignedprice", "readiness", "reversal")
    )
)

DROP = (
    """
LOCK TABLE billing_pricelist, billing_price, billing_charge, billing_chargeorder,
    billing_assignedprice, billing_payerchange, billing_reversal, billing_readiness
    IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM billing_pricelist) OR EXISTS (SELECT FROM billing_charge)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'billing.%') THEN
        RAISE EXCEPTION 'Keep the price lists, charges and history. Run manage.py migrate to restore the schema.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
    + "".join(f"DROP TRIGGER billing_keep ON billing_{table};\n" for table in TABLES)
    + "".join(
        f"DROP TRIGGER billing_complete ON billing_{table};\n" for table in ("pricelist", "charge")
    )
    + "".join(
        f"DROP TRIGGER billing_effect ON billing_{table};\n"
        for table in ("payerchange", "assignedprice", "readiness", "reversal")
    )
    + """
DROP TRIGGER billing_publish ON billing_pricelist;
DROP TRIGGER billing_charge_source ON billing_charge;
DROP TRIGGER billing_member ON billing_chargeorder;
DROP FUNCTION billing_keep();
DROP TRIGGER billing_check_batch ON billing_price;
DROP TRIGGER billing_check_batch ON billing_chargeorder;
DROP FUNCTION billing_check_batch();
DROP FUNCTION billing_complete();
DROP FUNCTION billing_effect();
DROP FUNCTION billing_publication();
DROP FUNCTION billing_charge_source();
DROP FUNCTION billing_member();
"""
)
