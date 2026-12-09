"""The database rules of reference intervals.

catalog.intervals refuses each of these earlier, with a message; the database refuses them
whatever path makes the change (a save, queryset.update, raw SQL), so a result that names an
interval keeps naming what it was compared with:

- An interval's id, what it applies to (component, species, sex, age range, breed), its limits
  exactly as typed, its unit, its first day, whether it is a demonstration value, and who added it
  when, never change. Its source text can be corrected. Its end, once given, is never removed. No
  interval is ever deleted: ending is the only way one stops applying.
- What applied on a day already past is not rewritten. The database has no laboratory clock. It
  reads the UTC date, (now() AT TIME ZONE 'UTC')::date, which no session's time zone moves and
  which is within one day of any laboratory's day, and refuses conservatively: an end set earlier
  than the UTC date - 1, and any change to an end on the UTC date + 1 or earlier (it may already
  have been reached in the laboratory's zone). It may refuse for up to a day what
  catalog.intervals, the exact rule, would allow.
- An interval is added only to a numeric component, in the component's unit, and a breed it names
  is a breed of its species.
- Two intervals of one component and species that would match the same subject on the same day
  with the same specificity (the same sex value or none, the same breed or none, both with
  overlapping age ranges or both with none) are refused when the second is added or its end moved.
  The check holds the component's row (FOR NO KEY UPDATE) first, as catalog.intervals does, so two
  such intervals saved at the same time are decided one after the other and the second is refused.
- A component's unit does not change while one of its intervals has no end, or an end later than
  the UTC date - 1, so the limits and the results entered against the component stay in one unit.
  This may refuse for up to a day after an interval has ended in the laboratory's zone;
  catalog.intervals.check_unit_change is the exact rule.
- The equal-match check and the unit check read under the component's lock, which is sound only
  when each statement sees what the previous holder of that lock committed: both refuse at an
  isolation stricter than READ COMMITTED (the rule of core.preferences), saying why.
- A limit and an age bound are finite numbers; a limit has at most 6 decimal places and 12 digits
  before the point.

Functions are this migration's own (named catalog_refinterval_*): nothing here depends on another
migration's functions. reset_demo, and the test runner's flush, empty the table with TRUNCATE,
which fires no trigger.

Unapplying removes these rules, so it is refused while any interval, or any audit event of one,
exists (REFUSE_WHILE_KEPT, the last operation, so on the reverse it runs first): a refused unapply
of 0005 must never leave the table without its rules. An empty database reverses cleanly.
"""

from django.db import migrations

REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    -- Wait for every transaction writing to the tables checked below, then count what it
    -- committed: without the lock, an interval added in a transaction still open would not be
    -- seen here, the removal of the rules would wait for that transaction and then go ahead with a committed
    -- interval whose audit event stays. The interval table is locked first, as a writer takes it
    -- before it writes the audit event, so the two never wait for each other in a circle. The
    -- migration's transaction keeps both locks until it ends, so nothing is written between this
    -- check and the removal of the rules.
    LOCK TABLE catalog_referenceinterval, core_auditevent IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_referenceinterval)
        OR EXISTS (
            SELECT 1 FROM core_auditevent WHERE object_type = 'catalog.referenceinterval'
        )
    THEN
        RAISE EXCEPTION 'catalog.0006_reference_interval_rules cannot be unapplied: the database '
            'holds reference intervals, or the recorded history of one. Removing the rules would leave '
            'them unprotected. Run '
            '"manage.py migrate catalog" to apply the catalog migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""

FUNCTIONS = r"""
CREATE FUNCTION catalog_refinterval_is_fixed() RETURNS trigger AS $$
DECLARE
    utc_day date := (now() AT TIME ZONE 'UTC')::date;
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'The id of a reference interval never changes.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Limits are compared as text so that a change of the decimal places typed (0.50 to 0.5)
    -- counts as a change.
    IF NEW.component_id IS DISTINCT FROM OLD.component_id
        OR NEW.species_id IS DISTINCT FROM OLD.species_id
        OR NEW.sex IS DISTINCT FROM OLD.sex
        OR NEW.age_from_days IS DISTINCT FROM OLD.age_from_days
        OR NEW.age_from_unit IS DISTINCT FROM OLD.age_from_unit
        OR NEW.age_under_days IS DISTINCT FROM OLD.age_under_days
        OR NEW.age_under_unit IS DISTINCT FROM OLD.age_under_unit
        OR NEW.breed_id IS DISTINCT FROM OLD.breed_id
        OR NEW.low::text IS DISTINCT FROM OLD.low::text
        OR NEW.high::text IS DISTINCT FROM OLD.high::text
        OR NEW.unit_id IS DISTINCT FROM OLD.unit_id
        OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
        OR NEW.is_demo IS DISTINCT FROM OLD.is_demo
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
    THEN
        RAISE EXCEPTION 'A reference interval''s subject, limits, unit and first day never change '
            'once saved. End it and add another.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.valid_to IS NOT NULL AND NEW.valid_to IS NULL THEN
        RAISE EXCEPTION 'A reference interval''s end, once given, is never removed.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- No laboratory clock here: the UTC date (no session's time zone moves it) is within a day
    -- of any laboratory's day, so these refuse conservatively, up to a day earlier than
    -- catalog.intervals, which is exact.
    IF NEW.valid_to IS DISTINCT FROM OLD.valid_to THEN
        IF OLD.valid_to IS NOT NULL AND OLD.valid_to <= utc_day + 1 THEN
            RAISE EXCEPTION 'A reference interval''s end within a day of today, or past, no '
                'longer moves: it may already have been reached.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.valid_to < utc_day - 1 THEN
            RAISE EXCEPTION 'A reference interval''s end is not set earlier than yesterday: what '
                'applied on a day already past is not rewritten.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_refinterval_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A reference interval is ended, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_refinterval_check() RETURNS trigger AS $$
DECLARE
    component_kind text;
    component_unit bigint;
    breed_species bigint;
    other bigint;
BEGIN
    -- The check below reads under the component's lock, which shows a writer what the previous
    -- holder committed only at READ COMMITTED; at a stricter isolation it reads a snapshot taken
    -- before the lock and could miss an equal interval saved meanwhile.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION 'Reference intervals are saved only at READ COMMITTED isolation: at % '
            'the check for an equal interval reads a snapshot older than the component''s lock.',
            upper(current_setting('transaction_isolation'))
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    -- Every save of an interval's matching or dates holds its component first, so that two
    -- saves for one component are decided one after the other.
    SELECT kind, unit_id INTO component_kind, component_unit
        FROM catalog_component WHERE id = NEW.component_id FOR NO KEY UPDATE;
    IF TG_OP = 'INSERT' THEN
        IF component_kind IS DISTINCT FROM 'numeric' THEN
            RAISE EXCEPTION 'Reference intervals are kept for numeric components only.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.unit_id IS DISTINCT FROM component_unit THEN
            RAISE EXCEPTION 'A reference interval is in its component''s unit.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.breed_id IS NOT NULL THEN
            SELECT species_id INTO breed_species FROM animals_breed WHERE id = NEW.breed_id;
            IF breed_species IS DISTINCT FROM NEW.species_id THEN
                RAISE EXCEPTION 'A reference interval''s breed is a breed of its species.'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;
    -- An interval ended on its first day applies on no day and matches nothing.
    IF NEW.valid_to IS NOT NULL AND NEW.valid_to <= NEW.valid_from THEN
        RETURN NEW;
    END IF;
    SELECT o.id INTO other
        FROM catalog_referenceinterval o
        WHERE o.component_id = NEW.component_id
            AND o.species_id = NEW.species_id
            AND o.id IS DISTINCT FROM NEW.id
            AND o.sex = NEW.sex
            AND o.breed_id IS NOT DISTINCT FROM NEW.breed_id
            AND (o.age_from_days IS NULL AND o.age_under_days IS NULL)
                = (NEW.age_from_days IS NULL AND NEW.age_under_days IS NULL)
            AND (NEW.age_under_days IS NULL OR COALESCE(o.age_from_days, 0) < NEW.age_under_days)
            AND (o.age_under_days IS NULL OR COALESCE(NEW.age_from_days, 0) < o.age_under_days)
            AND (o.valid_to IS NULL OR o.valid_to > o.valid_from)
            AND (NEW.valid_to IS NULL OR o.valid_from < NEW.valid_to)
            AND (o.valid_to IS NULL OR NEW.valid_from < o.valid_to)
        ORDER BY o.id
        LIMIT 1;
    IF other IS NOT NULL THEN
        RAISE EXCEPTION 'Reference interval % would match the same subjects on the same days '
            'with the same specificity.', other
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_refinterval_component_unit() RETURNS trigger AS $$
BEGIN
    IF NEW.unit_id IS NOT DISTINCT FROM OLD.unit_id THEN
        RETURN NEW;
    END IF;
    -- The check below reads the component's intervals, whose writers hold this row first: at a
    -- stricter isolation it reads a snapshot older than this row's lock and could miss an
    -- interval committed meanwhile.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION 'A component''s unit changes only at READ COMMITTED isolation: at % the '
            'check of its reference intervals reads a snapshot older than the component''s lock.',
            upper(current_setting('transaction_isolation'))
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    IF EXISTS (
        SELECT 1 FROM catalog_referenceinterval
        WHERE component_id = NEW.id
            AND (valid_to IS NULL OR valid_to > (now() AT TIME ZONE 'UTC')::date - 1)
    ) THEN
        -- The UTC date - 1: an end on that day has been reached in every zone.
        -- This may refuse for up to a day after an interval has ended in the laboratory's zone;
        -- catalog.intervals.check_unit_change is the exact rule.
        RAISE EXCEPTION 'A component''s unit does not change while one of its reference '
            'intervals has not ended.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGERS = """
CREATE TRIGGER catalog_referenceinterval_is_fixed
    BEFORE UPDATE ON catalog_referenceinterval
    FOR EACH ROW EXECUTE FUNCTION catalog_refinterval_is_fixed();
CREATE TRIGGER catalog_referenceinterval_is_kept
    BEFORE DELETE ON catalog_referenceinterval
    FOR EACH ROW EXECUTE FUNCTION catalog_refinterval_is_kept();
CREATE TRIGGER catalog_referenceinterval_check
    BEFORE INSERT OR UPDATE OF valid_to ON catalog_referenceinterval
    FOR EACH ROW EXECUTE FUNCTION catalog_refinterval_check();
CREATE TRIGGER catalog_component_interval_unit
    BEFORE UPDATE OF unit_id ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION catalog_refinterval_component_unit();
"""

CHECKS = """
ALTER TABLE catalog_referenceinterval
    ADD CONSTRAINT refinterval_low_digits
        CHECK (low IS NULL OR (scale(low) <= 6 AND abs(low) < 1000000000000)),
    ADD CONSTRAINT refinterval_high_digits
        CHECK (high IS NULL OR (scale(high) <= 6 AND abs(high) < 1000000000000)),
    ADD CONSTRAINT refinterval_limits_finite
        CHECK (
            (low IS NULL OR low NOT IN ('NaN', 'Infinity', '-Infinity'))
            AND (high IS NULL OR high NOT IN ('NaN', 'Infinity', '-Infinity'))
        ),
    ADD CONSTRAINT refinterval_ages_finite
        CHECK (
            (age_from_days IS NULL OR age_from_days NOT IN ('NaN', 'Infinity', '-Infinity'))
            AND (age_under_days IS NULL OR age_under_days NOT IN ('NaN', 'Infinity', '-Infinity'))
        );
"""

DROP = """
ALTER TABLE catalog_referenceinterval
    DROP CONSTRAINT IF EXISTS refinterval_ages_finite,
    DROP CONSTRAINT IF EXISTS refinterval_limits_finite,
    DROP CONSTRAINT IF EXISTS refinterval_high_digits,
    DROP CONSTRAINT IF EXISTS refinterval_low_digits;
DROP TRIGGER IF EXISTS catalog_component_interval_unit ON catalog_component;
DROP TRIGGER IF EXISTS catalog_referenceinterval_check ON catalog_referenceinterval;
DROP TRIGGER IF EXISTS catalog_referenceinterval_is_kept ON catalog_referenceinterval;
DROP TRIGGER IF EXISTS catalog_referenceinterval_is_fixed ON catalog_referenceinterval;
DROP FUNCTION IF EXISTS catalog_refinterval_component_unit();
DROP FUNCTION IF EXISTS catalog_refinterval_check();
DROP FUNCTION IF EXISTS catalog_refinterval_is_kept();
DROP FUNCTION IF EXISTS catalog_refinterval_is_fixed();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0005_reference_intervals")]

    operations = [
        migrations.RunSQL(FUNCTIONS + TRIGGERS + CHECKS, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
