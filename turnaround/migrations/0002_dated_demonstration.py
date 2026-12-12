"""Give two examples in a newly sealed demonstration their historical completion.

The usual status trigger remains the only writer. Do not take a timestamp from
the session. The optional transaction-local marker identifies a single order.
The date comes from that synthetic order itself and is bounded by the database
clock. Require the initial seal, lab, accession, specimen and order all to be
new in this transaction. Visible rows with a transaction still in progress are
our own, including writes made inside savepoints already released by a service.
"""

from django.db import migrations

CREATE = """
-- Visible rows from this transaction have either the top XID or a later
-- subtransaction XID. Ignore special XIDs and any earlier transaction.
CREATE FUNCTION turnaround_seed_write(stamp xid) RETURNS boolean AS $$
DECLARE
    top_id bigint := pg_current_xact_id()::text::bigint;
    -- Use the assigned top transaction as the baseline. age(xid) can have
    -- fixed an earlier baseline before the first write. XIDs wrap at 2^32.
    span constant bigint := 4294967296;
    distance bigint := mod(stamp::text::bigint - mod(top_id, span) + span, span);
BEGIN
    RETURN CASE WHEN stamp IN ('0', '1', '2') OR distance >= span / 2 THEN false
                ELSE COALESCE(pg_xact_status((top_id + distance)::text::xid8)
                    = 'in progress', false) END;
EXCEPTION WHEN invalid_parameter_value THEN
    -- A very old XID may wrap into the future. pg_xact_status rejects it.
    RETURN false;
END;
$$ LANGUAGE plpgsql;
CREATE FUNCTION turnaround_date_fresh_example() RETURNS trigger AS $$
DECLARE
    example_time timestamptz;
BEGIN
    IF pg_trigger_depth() < 2 THEN
        RETURN NEW;
    END IF;
    SELECT o.ordered_at + interval '1 hour' INTO example_time
    FROM accessions_orderedtest o
    JOIN accessions_specimen s ON s.id = o.specimen_id
    JOIN accessions_accession a ON a.id = o.accession_id AND a.id = s.accession_id
    WHERE o.id = NEW.order_id AND o.status = 'complete' AND s.is_demonstration
      AND a.received_at <= s.decided_at AND s.decided_at <= o.ordered_at
      AND turnaround_seed_write(o.xmin)
      AND turnaround_seed_write(s.xmin)
      AND turnaround_seed_write(a.xmin)
      AND EXISTS (
          SELECT FROM core_lab l, core_auditevent e
          WHERE l.id = 1 AND e.action = 'demo.seeded' AND e.object_type = 'core.lab'
            AND e.object_id = '1' AND e.after->>'seal' ~ '^[a-f0-9]{64}$'
            AND turnaround_seed_write(l.xmin)
            AND turnaround_seed_write(e.xmin)
      );
    IF example_time <= NEW.completed_at THEN
        NEW.completed_at := example_time;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER turnaround_date_fresh_example BEFORE INSERT ON turnaround_completion
    FOR EACH ROW WHEN (
        NEW.completed_at IS NOT NULL AND
        current_setting('openbga.indicator_example_order', true) = NEW.order_id::text
    ) EXECUTE FUNCTION turnaround_date_fresh_example();
"""

DROP = """
DROP TRIGGER turnaround_date_fresh_example ON turnaround_completion;
DROP FUNCTION turnaround_date_fresh_example();
DROP FUNCTION turnaround_seed_write(xid);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("turnaround", "0001_initial"),
        ("accessions", "0030_derived_specimens"),
        ("core", "0002_database_rules"),
    ]

    operations = [migrations.RunSQL(CREATE, DROP)]
