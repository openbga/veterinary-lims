"""The reference interval a number was judged against, as a foreign key (catalog.ReferenceInterval,
PROTECT: an interval a result names is never deleted, which the catalog refuses anyway).

A result names the interval with its copy (revision, limits, unit symbol, demonstration mark) or
neither (CHECK `*_interval_with_its_copy`). When written, the copy agrees with the interval: its
revision, its limits as written, whether it is a demonstration value, the symbol of its unit (read
FOR SHARE, the catalog's step 5, as the line's own unit is: results 0002), and its component is the
line's; a number "judged" is in the interval's unit and one "in another unit" is not. Later changes
to the interval (a corrected source or an end, which take a new revision) or to its unit's wording
leave the copy as it was. The interval row itself is read, not locked: what the copy holds of it
never changes, and its revision changes only under its component's lock, which the service holds
FOR SHARE while it saves (catalog step 3). A revision records its result's interval too.

Reversing this migration is refused while any record of the results app or any audit event of one
exists (GUARD, the last operation, so the first run on the way down).
"""

import django.db.models.deletion
from django.db import migrations, models

ISOLATION = """
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Results are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
"""

# results 0002's comparison of a revision with its result, with the interval named too.
RECORDS = """
CREATE OR REPLACE FUNCTION results_revision_records(r results_result, v results_resultrevision)
RETURNS boolean AS $$
    SELECT v.number IS NOT DISTINCT FROM r.revision
        AND v.kind IS NOT DISTINCT FROM r.kind
        AND v.value_text IS NOT DISTINCT FROM r.value_text
        AND v.qualifier IS NOT DISTINCT FROM r.qualifier
        AND v.value_decimal::text IS NOT DISTINCT FROM r.value_decimal::text
        AND v.choice_id IS NOT DISTINCT FROM r.choice_id
        AND v.not_done_reason IS NOT DISTINCT FROM r.not_done_reason
        AND v.unit_id IS NOT DISTINCT FROM r.unit_id
        AND v.unit_symbol IS NOT DISTINCT FROM r.unit_symbol
        AND v.collected_on IS NOT DISTINCT FROM r.collected_on
        AND v.age_days::text IS NOT DISTINCT FROM r.age_days::text
        AND v.judgement IS NOT DISTINCT FROM r.judgement
        AND v.interval_revision IS NOT DISTINCT FROM r.interval_revision
        AND v.interval_low::text IS NOT DISTINCT FROM r.interval_low::text
        AND v.interval_high::text IS NOT DISTINCT FROM r.interval_high::text
        AND v.interval_unit_symbol IS NOT DISTINCT FROM r.interval_unit_symbol
        AND v.interval_is_demo IS NOT DISTINCT FROM r.interval_is_demo
        AND v.flag IS NOT DISTINCT FROM r.flag
        AND v.is_demo IS NOT DISTINCT FROM r.is_demo
        AND v.changed_at IS NOT DISTINCT FROM r.changed_at
        AND v.changed_by_id IS NOT DISTINCT FROM r.changed_by_id{interval}
$$ LANGUAGE sql STABLE;
"""

CREATE = (
    RECORDS.format(interval="\n        AND v.interval_id IS NOT DISTINCT FROM r.interval_id")
    + """
CREATE FUNCTION results_result_interval_rules() RETURNS trigger AS $$
DECLARE
    found catalog_referenceinterval%ROWTYPE;
    symbol text := '';
BEGIN
"""
    + ISOLATION
    + """
    IF NEW.interval_id IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT * INTO found FROM catalog_referenceinterval WHERE id = NEW.interval_id;
    IF found.component_id IS DISTINCT FROM NEW.component_id THEN
        RAISE EXCEPTION 'A number is judged against a reference interval of its own component.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF found.revision IS DISTINCT FROM NEW.interval_revision
        OR found.low::text IS DISTINCT FROM NEW.interval_low::text
        OR found.high::text IS DISTINCT FROM NEW.interval_high::text
        OR found.is_demo IS DISTINCT FROM NEW.interval_is_demo
    THEN
        RAISE EXCEPTION 'A number keeps the reference interval it was judged against as the '
            'interval is when written: its revision, limits and demonstration mark.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF found.unit_id IS NOT NULL THEN
        SELECT u.symbol INTO symbol FROM catalog_unit u WHERE u.id = found.unit_id FOR SHARE;
    END IF;
    IF NEW.interval_unit_symbol IS DISTINCT FROM symbol THEN
        RAISE EXCEPTION 'A number keeps its reference interval''s unit symbol as the unit has it '
            'when the number is written.' USING ERRCODE = 'check_violation';
    END IF;
    IF (NEW.judgement = 'judged' AND found.unit_id IS DISTINCT FROM NEW.unit_id)
        OR (NEW.judgement = 'other_unit' AND found.unit_id IS NOT DISTINCT FROM NEW.unit_id)
    THEN
        RAISE EXCEPTION 'A number is compared only with an interval in its own unit, and one in '
            'another unit is said to be.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_result_interval_rules
    BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW EXECUTE FUNCTION results_result_interval_rules();
"""
)
DROP = """
DROP TRIGGER IF EXISTS results_result_interval_rules ON results_result;
DROP FUNCTION IF EXISTS results_result_interval_rules();
""" + RECORDS.format(interval="")

# Refuse the reverse while any record of the results app is kept: dropping the column would lose
# which interval each number was judged against. Plain SQL, self-contained; the last operation, so
# the first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision, results_ordercomment
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_result)
        OR EXISTS (SELECT 1 FROM results_resultrevision)
        OR EXISTS (SELECT 1 FROM results_ordercomment)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'results.%')
    THEN
        RAISE EXCEPTION 'Results or their history exist (result lines, their revisions, comments '
            'on orders): this migration is not reversed while they are kept. Nothing of the '
            'results app was changed; a migration of another app unapplied before this refusal '
            'is applied again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0006_reference_interval_rules"),
        ("results", "0002_result_database_rules"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="result",
            name="interval",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The reference interval the number was judged against (its copy follows).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.referenceinterval",
            ),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="interval",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The reference interval the number was judged against (its copy follows).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.referenceinterval",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("interval__isnull", True), ("interval_revision__isnull", True)),
                    models.Q(("interval__isnull", False), ("interval_revision__isnull", False)),
                    _connector="OR",
                ),
                name="result_interval_with_its_copy",
                violation_error_message="The interval a number was judged against is kept with its copy, and a copy only with its interval.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("interval__isnull", True), ("interval_revision__isnull", True)),
                    models.Q(("interval__isnull", False), ("interval_revision__isnull", False)),
                    _connector="OR",
                ),
                name="resultrevision_interval_with_its_copy",
                violation_error_message="The interval a number was judged against is kept with its copy, and a copy only with its interval.",
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
