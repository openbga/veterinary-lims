"""Keep new work separate from corrections and require a final replacement.

Ordering and opening an amendment already take the accession FOR UPDATE.
The report rules (0002) verify every predecessor, including the latest one.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION reports_new_add_ons(case_id bigint, version_id bigint) RETURNS boolean AS $$
    SELECT EXISTS (
        SELECT FROM accessions_orderedtest o
        WHERE o.accession_id = case_id AND o.requested_by = 'add_on' AND o.status <> 'cancelled'
          AND NOT EXISTS (
            SELECT FROM reports_reportedorder r WHERE r.version_id = $2 AND r.order_id = o.id AND r.state = 'reviewed'
          )
    )
$$ LANGUAGE sql STABLE;

CREATE FUNCTION reports_add_on_order() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM reports_amendment m JOIN reports_reportversion v ON v.id = m.base_id
        WHERE v.accession_id = NEW.accession_id
          AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = m.id)
    ) THEN
        RAISE EXCEPTION 'Release the open amendment before placing an add-on.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_add_on_order BEFORE INSERT ON accessions_orderedtest
    FOR EACH ROW WHEN (NEW.requested_by = 'add_on') EXECUTE FUNCTION reports_add_on_order();

CREATE FUNCTION reports_wait_for_add_ons() RETURNS trigger AS $$
DECLARE
    case_id bigint;
BEGIN
    -- Runs after reports_open_amendment has locked the accession and checked the base.
    SELECT accession_id INTO case_id FROM reports_reportversion WHERE id = NEW.base_id;
    IF reports_new_add_ons(case_id, NEW.base_id) THEN
        RAISE EXCEPTION 'Report or cancel the new add-ons before opening an amendment.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_wait_for_add_ons BEFORE INSERT ON reports_amendment
    FOR EACH ROW EXECUTE FUNCTION reports_wait_for_add_ons();

CREATE FUNCTION reports_add_on_final() RETURNS trigger AS $$
DECLARE
    previous record;
BEGIN
    PERFORM reports_amendment_isolation();
    PERFORM FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    SELECT id, kind INTO previous FROM reports_reportversion
        WHERE accession_id = NEW.accession_id ORDER BY number DESC LIMIT 1;
    IF previous.kind = 'final' AND reports_new_add_ons(NEW.accession_id, previous.id) THEN
        RAISE EXCEPTION 'A new add-on after a final report requires a final replacement.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_add_on_final BEFORE INSERT ON reports_reportversion
    FOR EACH ROW WHEN (NEW.kind = 'preliminary') EXECUTE FUNCTION reports_add_on_final();
"""

DROP = """
DROP TRIGGER reports_add_on_final ON reports_reportversion;
DROP FUNCTION reports_add_on_final();
DROP TRIGGER reports_wait_for_add_ons ON reports_amendment;
DROP FUNCTION reports_wait_for_add_ons();
DROP TRIGGER reports_add_on_order ON accessions_orderedtest;
DROP FUNCTION reports_add_on_order();
DROP FUNCTION reports_new_add_ons(bigint, bigint);
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_orderedtest, accessions_addonrequest
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM accessions_addonrequest) THEN
        RAISE EXCEPTION 'Accession records or their history exist for add-on tests. '
            'This migration cannot be reversed. Run "manage.py migrate" to restore any '
            'unapplied migrations.' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0053_add_on_tests"),
        ("reports", "0004_amended_reports"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
