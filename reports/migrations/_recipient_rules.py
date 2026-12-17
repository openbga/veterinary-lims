"""Keep the recipient range, version copies and manual dispatch records append-only.

Range boundaries are counts read under the accession lock, not wall-clock comparisons.
A revocation later in the transaction still leaves the version's original recipients intact.
"""

CREATE = """
CREATE FUNCTION reports_delivery_history() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Report recipients and delivery history cannot be changed or deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_recipient_history BEFORE UPDATE OR DELETE ON reports_reportrecipient
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_history();
CREATE TRIGGER reports_revocation_history BEFORE UPDATE OR DELETE ON reports_recipientrevocation
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_history();
CREATE TRIGGER reports_delivery_history BEFORE UPDATE OR DELETE ON reports_reportdelivery
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_history();
CREATE TRIGGER reports_dispatch_history BEFORE UPDATE OR DELETE ON reports_reportdispatch
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_history();
CREATE TRIGGER reports_notice_history BEFORE UPDATE OR DELETE ON reports_reportnoticeroute
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_history();

CREATE FUNCTION reports_recipient_rules() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    PERFORM reports_amendment_isolation();
    SELECT submitter_id, status INTO held FROM accessions_accession
        WHERE id = NEW.accession_id FOR UPDATE;
    IF held.status = 'cancelled' OR held.submitter_id = NEW.organization_id
       OR NEW.after_number <> (SELECT count(*) FROM reports_reportversion
                                 WHERE accession_id = NEW.accession_id)
       OR NOT EXISTS (SELECT FROM clients_client WHERE id = NEW.organization_id AND is_active)
       OR (NEW.site_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM clients_clientsite
            WHERE id = NEW.site_id AND client_id = NEW.organization_id AND is_active))
       OR (NEW.contact_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM clients_clientcontact
            WHERE id = NEW.contact_id AND client_id = NEW.organization_id AND is_active))
       OR (NEW.site_id IS NOT NULL AND EXISTS (
            SELECT FROM clients_clientcontact_sites WHERE clientcontact_id = NEW.contact_id)
            AND NOT EXISTS (SELECT FROM clients_clientcontact_sites
                WHERE clientcontact_id = NEW.contact_id AND clientsite_id = NEW.site_id))
    THEN
        RAISE EXCEPTION 'Choose an active additional recipient for the next report.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.replaces_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM reports_reportrecipient r JOIN reports_recipientrevocation s
            ON s.recipient_id = r.id
        WHERE r.id = NEW.replaces_id AND r.accession_id = NEW.accession_id
          AND s.through_number = NEW.after_number AND s.revoked_by_id = NEW.added_by_id)
    THEN
        RAISE EXCEPTION 'Revoke the previous recipient on this accession first.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT FROM reports_reportrecipient r WHERE r.accession_id = NEW.accession_id
          AND r.organization_id = NEW.organization_id AND r.method = NEW.method
          AND r.contact_id IS NOT DISTINCT FROM NEW.contact_id
          AND r.site_id IS NOT DISTINCT FROM NEW.site_id
          AND NOT EXISTS (SELECT FROM reports_recipientrevocation WHERE recipient_id = r.id))
    THEN
        RAISE EXCEPTION 'This recipient already has this delivery method.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_recipient_rules BEFORE INSERT ON reports_reportrecipient
    FOR EACH ROW EXECUTE FUNCTION reports_recipient_rules();

CREATE FUNCTION reports_revoke_recipient() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    PERFORM reports_amendment_isolation();
    SELECT a.id, a.status INTO held FROM accessions_accession a
        JOIN reports_reportrecipient r ON r.accession_id = a.id
        WHERE r.id = NEW.recipient_id FOR UPDATE OF a;
    IF NOT FOUND OR held.status = 'cancelled'
       OR NEW.through_number <> (SELECT count(*) FROM reports_reportversion
                                 WHERE accession_id = held.id)
    THEN
        RAISE EXCEPTION 'Revoke this recipient at the current report version.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_revoke_recipient BEFORE INSERT ON reports_recipientrevocation
    FOR EACH ROW EXECUTE FUNCTION reports_revoke_recipient();

CREATE FUNCTION reports_delivery_rules() RETURNS trigger AS $$
BEGIN
    PERFORM reports_amendment_isolation();
    IF NOT EXISTS (
        SELECT FROM reports_reportversion v
        JOIN reports_reportrecipient r ON r.accession_id = v.accession_id
        JOIN clients_client o ON o.id = r.organization_id
        LEFT JOIN clients_clientcontact c ON c.id = r.contact_id
        LEFT JOIN clients_clientsite s ON s.id = r.site_id
        WHERE v.id = NEW.version_id AND r.id = NEW.recipient_id
          AND r.after_number < v.number
          AND NOT EXISTS (SELECT FROM reports_recipientrevocation WHERE recipient_id = r.id)
          AND NEW.organization_name = o.name AND NEW.contact_name = coalesce(c.name, '')
          AND NEW.site_name = coalesce(s.name, '')
          AND EXISTS (SELECT FROM clients_client x WHERE x.id = r.organization_id AND x.is_active)
          AND (r.site_id IS NULL OR EXISTS (
            SELECT FROM clients_clientsite y
            WHERE y.id = r.site_id AND y.client_id = r.organization_id AND y.is_active))
          AND (r.contact_id IS NULL OR EXISTS (
            SELECT FROM clients_clientcontact z
            WHERE z.id = r.contact_id AND z.client_id = r.organization_id AND z.is_active))
          AND (r.site_id IS NULL
            OR NOT EXISTS (SELECT FROM clients_clientcontact_sites WHERE clientcontact_id = r.contact_id)
            OR EXISTS (SELECT FROM clients_clientcontact_sites
                WHERE clientcontact_id = r.contact_id AND clientsite_id = r.site_id)))
    THEN
        RAISE EXCEPTION 'A delivery belongs to an available recipient of this version at release.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_delivery_rules BEFORE INSERT ON reports_reportdelivery
    FOR EACH ROW EXECUTE FUNCTION reports_delivery_rules();

CREATE FUNCTION reports_all_deliveries() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM reports_reportrecipient r LEFT JOIN reports_recipientrevocation s
          ON s.recipient_id = r.id
        WHERE r.accession_id = NEW.accession_id AND r.after_number < NEW.number
          AND (s.id IS NULL OR s.through_number >= NEW.number)
          -- A route whose organization, site or contact is no longer available gets no copy.
          AND EXISTS (SELECT FROM clients_client x WHERE x.id = r.organization_id AND x.is_active)
          AND (r.site_id IS NULL OR EXISTS (
            SELECT FROM clients_clientsite y
            WHERE y.id = r.site_id AND y.client_id = r.organization_id AND y.is_active))
          AND (r.contact_id IS NULL OR EXISTS (
            SELECT FROM clients_clientcontact z
            WHERE z.id = r.contact_id AND z.client_id = r.organization_id AND z.is_active))
          AND (r.site_id IS NULL
            OR NOT EXISTS (SELECT FROM clients_clientcontact_sites WHERE clientcontact_id = r.contact_id)
            OR EXISTS (SELECT FROM clients_clientcontact_sites
                WHERE clientcontact_id = r.contact_id AND clientsite_id = r.site_id))
          AND NOT EXISTS (SELECT FROM reports_reportdelivery
                          WHERE recipient_id = r.id AND version_id = NEW.id))
    THEN
        RAISE EXCEPTION 'Record every recipient of the report at release unless it is unavailable.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER reports_all_deliveries AFTER INSERT ON reports_reportversion
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reports_all_deliveries();

CREATE FUNCTION reports_dispatch_rules() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    PERFORM reports_amendment_isolation();
    SELECT r.id, r.method, v.released_at INTO held FROM reports_reportdelivery d
        JOIN reports_reportversion v ON v.id = d.version_id
        JOIN reports_reportrecipient r ON r.id = d.recipient_id
        JOIN accessions_accession a ON a.id = r.accession_id
        WHERE d.id = NEW.delivery_id FOR UPDATE OF a;
    IF NOT FOUND OR held.method NOT IN ('mail', 'fax') OR NEW.sent_at < held.released_at
       OR EXISTS (SELECT FROM reports_recipientrevocation
                  WHERE recipient_id = held.id AND revoked_at <= NEW.sent_at)
    THEN
        RAISE EXCEPTION 'Record only a mail or fax delivery sent after release and before any revocation.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_dispatch_rules BEFORE INSERT ON reports_reportdispatch
    FOR EACH ROW EXECUTE FUNCTION reports_dispatch_rules();

CREATE FUNCTION reports_notice_delivery() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM reports_reportdelivery d
        JOIN reports_reportrecipient r ON r.id = d.recipient_id
        JOIN accounts_user u ON u.client_id = r.organization_id
        WHERE d.id = NEW.delivery_id AND d.version_id = NEW.version_id
          AND r.method = 'portal' AND u.id = NEW.account_id)
    THEN
        RAISE EXCEPTION 'A recipient notice belongs to the portal delivery of this version.'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'reports_notice_delivery';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_notice_delivery BEFORE INSERT ON reports_reportnoticeroute
    FOR EACH ROW WHEN (NEW.delivery_id IS NOT NULL) EXECUTE FUNCTION reports_notice_delivery();
"""

DROP = """
DROP TRIGGER reports_notice_delivery ON reports_reportnoticeroute;
DROP FUNCTION reports_notice_delivery();
DROP TRIGGER reports_dispatch_rules ON reports_reportdispatch;
DROP FUNCTION reports_dispatch_rules();
DROP TRIGGER reports_all_deliveries ON reports_reportversion;
DROP FUNCTION reports_all_deliveries();
DROP TRIGGER reports_delivery_rules ON reports_reportdelivery;
DROP FUNCTION reports_delivery_rules();
DROP TRIGGER reports_revoke_recipient ON reports_recipientrevocation;
DROP FUNCTION reports_revoke_recipient();
DROP TRIGGER reports_recipient_rules ON reports_reportrecipient;
DROP FUNCTION reports_recipient_rules();
DROP TRIGGER reports_notice_history ON reports_reportnoticeroute;
DROP TRIGGER reports_dispatch_history ON reports_reportdispatch;
DROP TRIGGER reports_delivery_history ON reports_reportdelivery;
DROP TRIGGER reports_revocation_history ON reports_recipientrevocation;
DROP TRIGGER reports_recipient_history ON reports_reportrecipient;
DROP FUNCTION reports_delivery_history();
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE reports_reportrecipient, reports_recipientrevocation,
        reports_reportdelivery, reports_reportdispatch, reports_reportnoticeroute
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM reports_reportrecipient)
       OR EXISTS (SELECT FROM reports_recipientrevocation)
       OR EXISTS (SELECT FROM reports_reportdelivery)
       OR EXISTS (SELECT FROM reports_reportdispatch)
       OR EXISTS (SELECT FROM core_auditevent WHERE object_type IN (
            'reports.reportrecipient', 'reports.recipientrevocation',
            'reports.reportdelivery', 'reports.reportdispatch'))
    THEN
        RAISE EXCEPTION 'Report recipient or delivery history exists. Keep these tables '
            'and run "manage.py migrate" to restore any unapplied migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
