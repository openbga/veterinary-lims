"""The database rules of released reports.

A report version is kept as it was released, never changed or deleted, and so is each order it
reports and each download of it. When a version is written:

- its number is its accession's next, from 1 without a gap, and its code the accession's number,
  "-R" and that number (`26-000123-R2`);
- its kind agrees with the accession's rows as they stand: final exactly when the accession has a
  specimen, none of its specimens waits for a decision and every one of its orders is reviewed or
  cancelled; preliminary otherwise; an accession with no specimen takes none;
- it keeps its PDF with the PDF's SHA-256 and size (the bytes begin as a PDF), and its frozen copy
  (canonical JSON) with the copy's SHA-256; its release details (JSON) name its code, number,
  kind and time, the account that released it as the report names it, and the codes and kinds of
  every earlier version of its accession, in order, as the versions it replaces;
- it says how many orders its accession has, and when its transaction commits it reports each of
  them exactly once (ReportedOrder): an order of its own accession, reviewed exactly when the
  order is reviewed (with the review that accepted it, the order's latest), cancelled exactly when
  it is cancelled, pending otherwise. No order is added to a version afterwards.

A version's rows are read under the accession's row held FOR SHARE, so a change to its specimens or
orders (each writer holds the accession FOR UPDATE first: accessions.specimens, accessions.orders,
results.services, results.reviews) has committed or waits; the release service holds the row FOR
UPDATE already (reports.services, lock step 2), so for it this adds no wait. These checks decide
from reads, so they refuse at an isolation stricter than READ COMMITTED, as the services do. Who
may release, whether a cancelled accession takes a version, and what the page showed are the
service's rules. reset_demo, and the test runner's flush, empty the tables with TRUNCATE, which
fires no trigger.

Reversing this migration (dropping the rules) is refused while a version, a reported order, a
download or an audit event of a report version exists (GUARD, the last operation, so the first
run on the way down); reports.0001 refuses dropping the tables likewise.
"""

from django.db import migrations

ISOLATION = """
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Reports are released only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
"""

CREATE = (
    """
CREATE FUNCTION reports_version_rules() RETURNS trigger AS $$
DECLARE
    held record;
    specimens integer;
    undecided integer;
    orders integer;
    unfinished integer;
    earlier jsonb;
    earlier_kinds jsonb;
    release jsonb;
    releaser text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A released report version is kept as it was released, never changed or '
            'deleted.' USING ERRCODE = 'check_violation';
    END IF;
"""
    + ISOLATION
    + """
    SELECT number INTO held FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    IF NEW.code IS DISTINCT FROM held.number || '-R' || NEW.number THEN
        RAISE EXCEPTION 'A report version''s number is its accession''s number, -R and the '
            'version''s number.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number IS DISTINCT FROM 1 + COALESCE(
        (SELECT max(number) FROM reports_reportversion WHERE accession_id = NEW.accession_id), 0
    ) THEN
        RAISE EXCEPTION 'An accession''s report versions are numbered from 1 without a gap.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT count(*), count(*) FILTER (WHERE decision = 'pending') INTO specimens, undecided
    FROM accessions_specimen WHERE accession_id = NEW.accession_id;
    SELECT count(*), count(*) FILTER (WHERE status NOT IN ('reviewed', 'cancelled'))
    INTO orders, unfinished
    FROM accessions_orderedtest WHERE accession_id = NEW.accession_id;
    IF specimens = 0 THEN
        RAISE EXCEPTION 'A report version reports an accession that has a specimen.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.kind = 'final') IS DISTINCT FROM (undecided = 0 AND unfinished = 0) THEN
        RAISE EXCEPTION 'A report version is final exactly when every specimen of its accession '
            'is decided and every order is reviewed or cancelled.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.orders_count IS DISTINCT FROM orders THEN
        RAISE EXCEPTION 'A report version reports every order of its accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.pdf_sha256 IS DISTINCT FROM encode(sha256(NEW.pdf), 'hex')
        OR NEW.pdf_size IS DISTINCT FROM octet_length(NEW.pdf)
        OR substring(NEW.pdf FROM 1 FOR 5) IS DISTINCT FROM '\\x255044462d'::bytea
    THEN
        RAISE EXCEPTION 'A report version keeps its PDF with the PDF''s SHA-256 and size.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT (NEW.content IS JSON OBJECT)
        OR NEW.content_sha256 IS DISTINCT FROM encode(sha256(convert_to(NEW.content, 'UTF8')), 'hex')
    THEN
        RAISE EXCEPTION 'A report version keeps its copy, a JSON object, with the copy''s SHA-256.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT (NEW.release IS JSON OBJECT) THEN
        RAISE EXCEPTION 'A report version''s release details are a JSON object.'
            USING ERRCODE = 'check_violation';
    END IF;
    release := NEW.release::jsonb;
    -- The releaser as the report names them: first and last names joined by a space, spaces at
    -- either end left out, or the username (reports.content.person composes it the same way).
    SELECT COALESCE(NULLIF(btrim(first_name || ' ' || last_name, ' '), ''), username)
    INTO releaser FROM accounts_user WHERE id = NEW.released_by_id;
    SELECT COALESCE(jsonb_agg(code ORDER BY number), '[]'::jsonb),
        COALESCE(jsonb_agg(kind ORDER BY number), '[]'::jsonb)
    INTO earlier, earlier_kinds
    FROM reports_reportversion WHERE accession_id = NEW.accession_id;
    IF release->>'code' IS DISTINCT FROM NEW.code
        OR release->'number' IS DISTINCT FROM to_jsonb(NEW.number)
        OR release->>'kind' IS DISTINCT FROM NEW.kind
        OR jsonb_typeof(release->'released_at') IS DISTINCT FROM 'string'
        OR (release->>'released_at')::timestamptz IS DISTINCT FROM NEW.released_at
        OR release->'replaces' IS DISTINCT FROM earlier
        OR release->'replaced_kinds' IS DISTINCT FROM earlier_kinds
        OR jsonb_typeof(release->'released_by') IS DISTINCT FROM 'string'
        OR release->>'released_by' IS DISTINCT FROM releaser
    THEN
        RAISE EXCEPTION 'A report version''s release details name its code, number, kind, time '
            'and the account that released it, and every earlier version of its accession, with '
            'its kind, as the versions it replaces.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_version_rules
    BEFORE INSERT OR UPDATE OR DELETE ON reports_reportversion
    FOR EACH ROW EXECUTE FUNCTION reports_version_rules();

-- When the version's transaction commits, it reports each of its accession's orders once.
CREATE FUNCTION reports_version_reports_every_order() RETURNS trigger AS $$
BEGIN
    IF (SELECT count(*) FROM reports_reportedorder WHERE version_id = NEW.id)
        IS DISTINCT FROM NEW.orders_count
    THEN
        RAISE EXCEPTION 'A report version reports every order of its accession, each once.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER reports_version_reports_every_order
    AFTER INSERT ON reports_reportversion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION reports_version_reports_every_order();

-- An order as a version reports it: of the version's accession, in the state it stands in, a
-- reviewed one with the review that accepted it; never one more than the version counted.
CREATE FUNCTION reports_reportedorder_rules() RETURNS trigger AS $$
DECLARE
    version record;
    found record;
    latest record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'An order as a report version reports it is kept as released, never '
            'changed or deleted.' USING ERRCODE = 'check_violation';
    END IF;
"""
    + ISOLATION
    + """
    SELECT accession_id, orders_count INTO version
    FROM reports_reportversion WHERE id = NEW.version_id;
    SELECT accession_id, status INTO found
    FROM accessions_orderedtest WHERE id = NEW.order_id FOR SHARE;
    IF found.accession_id IS DISTINCT FROM version.accession_id THEN
        RAISE EXCEPTION 'A report version reports the orders of its own accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.state = 'reviewed') IS DISTINCT FROM (found.status = 'reviewed')
        OR (NEW.state = 'cancelled') IS DISTINCT FROM (found.status = 'cancelled')
    THEN
        RAISE EXCEPTION 'A report version reports an order as it stands: reviewed, cancelled or '
            'pending.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.state = 'reviewed' THEN
        SELECT id, decision INTO latest
        FROM results_review WHERE order_id = NEW.order_id ORDER BY number DESC LIMIT 1;
        IF latest.id IS DISTINCT FROM NEW.review_id
            OR latest.decision IS DISTINCT FROM 'accepted'
        THEN
            RAISE EXCEPTION 'A reviewed order is reported with the review that accepted it.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF (SELECT count(*) FROM reports_reportedorder WHERE version_id = NEW.version_id)
        >= version.orders_count
    THEN
        RAISE EXCEPTION 'A report version reports each order of its accession once, when it is '
            'released.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_reportedorder_rules
    BEFORE INSERT OR UPDATE OR DELETE ON reports_reportedorder
    FOR EACH ROW EXECUTE FUNCTION reports_reportedorder_rules();

CREATE FUNCTION reports_download_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A download of a report version is kept as recorded, never changed or '
        'deleted.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_download_kept
    BEFORE UPDATE OR DELETE ON reports_download
    FOR EACH ROW EXECUTE FUNCTION reports_download_kept();
"""
)
DROP = """
DROP TRIGGER IF EXISTS reports_download_kept ON reports_download;
DROP FUNCTION IF EXISTS reports_download_kept();
DROP TRIGGER IF EXISTS reports_reportedorder_rules ON reports_reportedorder;
DROP FUNCTION IF EXISTS reports_reportedorder_rules();
DROP TRIGGER IF EXISTS reports_version_reports_every_order ON reports_reportversion;
DROP FUNCTION IF EXISTS reports_version_reports_every_order();
DROP TRIGGER IF EXISTS reports_version_rules ON reports_reportversion;
DROP FUNCTION IF EXISTS reports_version_rules();
"""

# Refuse the reverse while a version, a reported order or a download is kept, or the history of a
# version. First hold the tables, then look. Plain SQL, self-contained; the last operation, so the
# first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE reports_reportversion, reports_reportedorder, reports_download
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM reports_reportversion)
        OR EXISTS (SELECT 1 FROM reports_reportedorder)
        OR EXISTS (SELECT 1 FROM reports_download)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'reports.%')
    THEN
        RAISE EXCEPTION 'Released report versions or their history exist: the rules that keep '
            'them are not dropped while they are kept. Nothing of the reports app was changed; a '
            'migration of another app unapplied before this refusal is applied again by running '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0001_reports"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
