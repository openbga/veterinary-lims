"""Cancellation keeps the reviewed order but ends new activity on its matches."""

from django.db import migrations

RULES = """
CREATE FUNCTION conditions_active_accession() RETURNS trigger AS $$
DECLARE
    review_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'conditions_match' THEN
        review_key := NEW.review_id;
    ELSE
        SELECT review_id INTO review_key FROM conditions_match WHERE id = NEW.match_id;
    END IF;

    -- Acquire the accession before the existing order and match guards. A cancellation
    -- in progress wins before this statement rechecks the latest status under lock.
    PERFORM 1 FROM accessions_accession a
        JOIN accessions_orderedtest o ON o.accession_id = a.id
        JOIN results_review rv ON rv.order_id = o.id
        WHERE rv.id = review_key AND a.status <> 'cancelled'
        FOR SHARE OF a;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Only an active accession accepts matches or notifications.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER condition_active_accession BEFORE INSERT ON conditions_match
    FOR EACH ROW EXECUTE FUNCTION conditions_active_accession();
CREATE TRIGGER condition_active_accession BEFORE INSERT ON conditions_notification
    FOR EACH ROW EXECUTE FUNCTION conditions_active_accession();
"""

REVERSE = """
DROP TRIGGER condition_active_accession ON conditions_notification;
DROP TRIGGER condition_active_accession ON conditions_match;
DROP FUNCTION conditions_active_accession();
"""


# Run first on the way down. A refused rollback must leave both insert guards in
# place even when the only surviving reference is an audit event or access note.
GUARD = """
DO $$
BEGIN
    LOCK TABLE conditions_condition, conditions_rule, conditions_match, conditions_notification
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM conditions_condition) OR EXISTS (SELECT FROM conditions_rule)
        OR EXISTS (SELECT FROM conditions_match) OR EXISTS (SELECT FROM conditions_notification)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'conditions.%')
        OR EXISTS (SELECT FROM core_accessrecord WHERE object_type LIKE 'conditions.%')
    THEN
        RAISE EXCEPTION 'Condition records or their history exist. The cancellation guards '
            'must stay in place. Apply other migrations unapplied before this refusal with '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("conditions", "0001_notification_records")]

    operations = [
        migrations.RunSQL(RULES, REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
