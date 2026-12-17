import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import results.models

# The result and the rule must describe the very same line. The query used by the
# review service is also the insertion guard, including for an earlier catalog revision.
# Publication takes the same transaction lock exclusively before assigning its version.
RULES = r"""
CREATE FUNCTION conditions_candidates(review_key bigint)
RETURNS TABLE(code varchar, rule_id bigint, result_revision_id bigint, due_at timestamptz)
LANGUAGE SQL STABLE AS $$
    SELECT c.code, v.id, rr.id, rv.reviewed_at + c.target_minutes * interval '1 minute'
    FROM results_review rv
    JOIN accessions_orderedtest o ON o.id = rv.order_id
    JOIN results_result r ON r.order_id = o.id
    JOIN results_resultrevision rr ON rr.result_id = r.id AND rr.number = r.revision
    JOIN conditions_condition c ON c.component_id = r.component_id
    JOIN catalog_testrevision tr ON tr.id = c.test_revision_id AND tr.test_id = o.test_id
    JOIN conditions_rule v ON v.condition_id = c.id
    JOIN LATERAL jsonb_array_elements(tr.content->'components') line
        ON (line->>'id')::bigint = r.component_id
    WHERE rv.id = review_key AND rv.decision = 'accepted' AND o.status = 'reviewed'
        AND NOT EXISTS (SELECT FROM results_review later
                        WHERE later.order_id = o.id AND later.number > rv.number)
        AND c.is_active AND c.published_at <= rv.reviewed_at
        AND NOT EXISTS (SELECT FROM conditions_condition later
                        WHERE later.code = c.code AND later.revision > c.revision)
        AND rr.not_done_reason = '' AND rr.kind = line->>'kind'
        AND CASE rr.kind
            WHEN 'choice' THEN rr.choice_id = v.choice_id
            -- Native and enhanced forms disagree on CR LF vs LF. Keep both original
            -- texts intact and compare their line breaks, including repeats, as LF.
            WHEN 'text' THEN
                replace(replace(rr.value_text, E'\r\n', E'\n'), E'\r', E'\n') COLLATE "C"
                = replace(replace(v.value, E'\r\n', E'\n'), E'\r', E'\n')
            WHEN 'numeric' THEN rr.value_decimal = v.number AND rr.qualifier = v.qualifier
                AND rr.unit_id IS NOT DISTINCT FROM (line->'unit'->>'id')::bigint
            ELSE false
        END
$$;

CREATE FUNCTION conditions_protect() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Condition and notification history cannot be updated or deleted.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Condition records require READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION conditions_publish() RETURNS trigger AS $$
DECLARE
    previous conditions_condition;
BEGIN
    PERFORM pg_advisory_xact_lock(76172,1);
    SELECT * INTO previous FROM conditions_condition WHERE code = NEW.code
        ORDER BY revision DESC LIMIT 1;
    IF NEW.revision <> COALESCE(previous.revision, 0) + 1
        OR NEW.published_at < previous.published_at
        OR NEW.component_id <> previous.component_id
        OR (NOT NEW.is_active AND (NOT previous.is_active OR
            (NEW.test_revision_id, NEW.authority, NEW.category, NEW.name, NEW.list_version,
             NEW.source, NEW.target_minutes, NEW.unit_symbol) IS DISTINCT FROM
            (previous.test_revision_id, previous.authority, previous.category, previous.name,
             previous.list_version, previous.source, previous.target_minutes, previous.unit_symbol)))
        OR NOT EXISTS (
            SELECT FROM catalog_testrevision tr
            JOIN catalog_component cp ON cp.test_id = tr.test_id
            JOIN LATERAL jsonb_array_elements(tr.content->'components') line
                ON (line->>'id')::bigint = cp.id AND line->>'kind' = cp.kind
            WHERE tr.id = NEW.test_revision_id AND cp.id = NEW.component_id
                AND cp.kind IN ('numeric', 'text', 'choice')
                AND (NOT NEW.is_active OR NEW.unit_symbol = COALESCE((
                    SELECT u.symbol FROM catalog_unit u
                    WHERE u.id = (line->'unit'->>'id')::bigint
                ), ''))
        )
    THEN
        RAISE EXCEPTION 'Invalid condition revision or test line.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION conditions_values() RETURNS trigger AS $$
DECLARE
    spec jsonb;
    expected integer;
    numeric_text text;
BEGIN
    SELECT line, c.rule_count INTO spec, expected
    FROM conditions_condition c
    JOIN catalog_testrevision tr ON c.test_revision_id = tr.id
    JOIN LATERAL jsonb_array_elements(tr.content->'components') line
        ON (line->>'id')::bigint = c.component_id
    WHERE c.id = NEW.condition_id FOR UPDATE OF c;
    IF NOT FOUND OR (SELECT count(*) FROM conditions_rule WHERE condition_id = NEW.condition_id)
        >= expected THEN
        RAISE EXCEPTION 'A published set of values is closed.' USING ERRCODE = 'check_violation';
    END IF;
    IF spec->>'kind' = 'numeric' THEN
        numeric_text := substring(NEW.value FROM length(NEW.qualifier) + 1);
        IF NEW.choice_id IS NOT NULL OR NEW.number IS NULL
            OR left(NEW.value, length(NEW.qualifier)) <> NEW.qualifier
            OR NEW.value !~ '^([<>] ?)?-?(0|[1-9][0-9]{0,11})([.][0-9]{1,6})?$'
            OR length(split_part(numeric_text, '.', 2)) > (spec->>'decimals')::int
            OR numeric_text::numeric <> NEW.number
        THEN
            RAISE EXCEPTION 'The number and qualifier must agree with the line and value.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.number IS NOT NULL OR NEW.qualifier <> ''
        OR (spec->>'kind' = 'text' AND (NEW.choice_id IS NOT NULL OR expected <> 1))
        OR (spec->>'kind' = 'choice' AND NOT EXISTS (
            SELECT FROM catalog_choicevalue
            WHERE id = NEW.choice_id AND choice_list_id = (spec->'choice_list'->>'id')::bigint
                AND label = NEW.value AND is_active
        ))
    THEN
        RAISE EXCEPTION 'The value must agree with the test line.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION conditions_complete() RETURNS trigger AS $$
BEGIN
    IF NEW.rule_count <> (SELECT count(*) FROM conditions_rule WHERE condition_id = NEW.id) THEN
        RAISE EXCEPTION 'A condition must contain its complete set of values.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION conditions_match_check() RETURNS trigger AS $$
BEGIN
    PERFORM 1 FROM accessions_orderedtest o JOIN results_review rv ON rv.order_id = o.id
        WHERE rv.id = NEW.review_id FOR SHARE OF o;
    PERFORM pg_advisory_xact_lock_shared(76172,1);
    IF NOT EXISTS (
        SELECT FROM conditions_candidates(NEW.review_id)
        WHERE (code, rule_id, result_revision_id, due_at) =
              (NEW.code, NEW.rule_id, NEW.result_revision_id, NEW.due_at)
    ) THEN
        RAISE EXCEPTION 'A match requires the accepted review and its exact result and rule.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION conditions_notification_check() RETURNS trigger AS $$
DECLARE
    latest conditions_notification;
BEGIN
    PERFORM 1 FROM conditions_match m
        JOIN results_review rv ON rv.id = m.review_id
        JOIN accessions_orderedtest o ON o.id = rv.order_id
        JOIN results_resultrevision rr ON rr.id = m.result_revision_id
        JOIN results_result r ON r.id = rr.result_id
        WHERE m.id = NEW.match_id AND o.status = 'reviewed' AND rr.number = r.revision
        FOR SHARE OF o;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Only a current match accepts a notification.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM 1 FROM conditions_match WHERE id = NEW.match_id FOR UPDATE;
    SELECT entry.* INTO latest FROM conditions_notification entry
        WHERE entry.match_id = NEW.match_id AND NOT EXISTS (
            SELECT FROM conditions_notification later WHERE later.previous_id = entry.id
        );
    IF latest.id IS DISTINCT FROM NEW.previous_id OR NEW.recorded_at < latest.recorded_at
        OR (NEW.action = 'record') <> (latest.id IS NULL OR latest.action = 'withdraw')
    THEN
        RAISE EXCEPTION 'This notification must follow the latest entry for this match.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER condition_publish BEFORE INSERT ON conditions_condition
    FOR EACH ROW EXECUTE FUNCTION conditions_publish();
CREATE CONSTRAINT TRIGGER condition_complete AFTER INSERT ON conditions_condition
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conditions_complete();
CREATE TRIGGER rule_check BEFORE INSERT ON conditions_rule
    FOR EACH ROW EXECUTE FUNCTION conditions_values();
CREATE TRIGGER match_check BEFORE INSERT ON conditions_match
    FOR EACH ROW EXECUTE FUNCTION conditions_match_check();
CREATE TRIGGER notification_check BEFORE INSERT ON conditions_notification
    FOR EACH ROW EXECUTE FUNCTION conditions_notification_check();
"""

TABLES = ("conditions_condition", "conditions_rule", "conditions_match", "conditions_notification")
for table in TABLES:
    RULES += f"""
CREATE TRIGGER append_only BEFORE INSERT OR UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION conditions_protect();
"""

REVERSE = """
DO $$
BEGIN
    LOCK TABLE conditions_condition, conditions_rule, conditions_match, conditions_notification
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM conditions_condition) OR EXISTS (SELECT FROM conditions_rule)
        OR EXISTS (SELECT FROM conditions_match) OR EXISTS (SELECT FROM conditions_notification)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'conditions.%')
        OR EXISTS (SELECT FROM core_accessrecord WHERE object_type LIKE 'conditions.%')
    THEN
        RAISE EXCEPTION 'Condition records or their history exist. Apply any other migrations '
            'unapplied before this refusal with "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER condition_publish ON conditions_condition;
DROP TRIGGER condition_complete ON conditions_condition;
DROP TRIGGER rule_check ON conditions_rule;
DROP TRIGGER match_check ON conditions_match;
DROP TRIGGER notification_check ON conditions_notification;
DROP FUNCTION conditions_candidates(bigint);
DROP FUNCTION conditions_publish();
DROP FUNCTION conditions_values();
DROP FUNCTION conditions_complete();
DROP FUNCTION conditions_match_check();
DROP FUNCTION conditions_notification_check();
"""
for table in TABLES:
    REVERSE += f"DROP TRIGGER append_only ON {table};\n"
REVERSE += "DROP FUNCTION conditions_protect();"


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("catalog", "0006_reference_interval_rules"),
        ("core", "0001_initial"),
        ("results", "0004_review_database_rules"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Condition",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("code", models.CharField(max_length=20)),
                ("revision", models.PositiveIntegerField()),
                ("list_version", models.CharField(max_length=80)),
                ("name", models.CharField(max_length=120)),
                ("authority", models.CharField(max_length=160)),
                ("category", models.CharField(max_length=80)),
                ("source", models.TextField(max_length=2000)),
                ("target_minutes", models.PositiveIntegerField()),
                ("unit_symbol", models.CharField(blank=True, max_length=40)),
                ("rule_count", models.PositiveIntegerField()),
                ("is_active", models.BooleanField()),
                ("published_at", models.DateTimeField()),
                ("reason", models.TextField(blank=True, max_length=2000)),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="catalog.component"
                    ),
                ),
                (
                    "published_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "test_revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="catalog.testrevision"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Match",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("code", models.CharField(max_length=20)),
                ("due_at", models.DateTimeField(db_index=True)),
                (
                    "result_revision",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="results.resultrevision"
                    ),
                ),
                (
                    "review",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="results.review"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Notification",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("record", "Recorded"),
                            ("correct", "Corrected"),
                            ("withdraw", "Withdrawn"),
                        ],
                        max_length=10,
                    ),
                ),
                ("authority", models.CharField(blank=True, max_length=160)),
                ("person", models.CharField(blank=True, max_length=120)),
                ("channel", models.CharField(blank=True, max_length=80)),
                ("notified_by", models.CharField(blank=True, max_length=120)),
                ("notified_at", models.DateTimeField(null=True)),
                ("case_class", models.CharField(blank=True, max_length=80)),
                ("follow_up", models.TextField(blank=True, max_length=2000)),
                ("reason", models.TextField(blank=True, max_length=2000)),
                ("recorded_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "match",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="entries",
                        to="conditions.match",
                    ),
                ),
                (
                    "previous",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="successor",
                        to="conditions.notification",
                    ),
                ),
                (
                    "recorded_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Rule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("value", models.TextField(max_length=2000)),
                (
                    "qualifier",
                    models.CharField(
                        blank=True,
                        choices=[("", "Exact"), ("<", "Less than"), (">", "Greater than")],
                        max_length=1,
                    ),
                ),
                (
                    "number",
                    results.models.ExactDecimalField(decimal_places=6, max_digits=18, null=True),
                ),
                (
                    "choice",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="catalog.choicevalue",
                    ),
                ),
                (
                    "condition",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="rules",
                        to="conditions.condition",
                    ),
                ),
            ],
            options={
                "ordering": ["pk"],
            },
        ),
        migrations.AddField(
            model_name="match",
            name="rule",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, to="conditions.rule"
            ),
        ),
        migrations.AddConstraint(
            model_name="condition",
            constraint=models.UniqueConstraint(
                fields=("code", "revision"), name="condition_revision"
            ),
        ),
        migrations.AddConstraint(
            model_name="condition",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("code__regex", "^[A-Z0-9][A-Z0-9_-]*$"),
                    ("target_minutes__gt", 0),
                    (
                        "authority__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "category__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "list_version__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "name__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "source__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    models.Q(
                        models.Q(("is_active", True), ("reason", ""), ("revision", 1)),
                        models.Q(
                            ("revision__gt", 1),
                            (
                                "reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                        ),
                        _connector="OR",
                    ),
                    models.Q(
                        models.Q(("is_active", True), ("rule_count__gt", 0)),
                        models.Q(("is_active", False), ("rule_count", 0)),
                        _connector="OR",
                    ),
                ),
                name="condition_policy_present",
            ),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.UniqueConstraint(
                condition=models.Q(("previous", None)),
                fields=("match",),
                name="notification_first_once",
            ),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        models.Q(("action", "record"), ("reason", "")),
                        models.Q(
                            ("action__in", ("correct", "withdraw")),
                            ("previous__isnull", False),
                            (
                                "reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                        ),
                        _connector="OR",
                    ),
                    models.Q(
                        models.Q(
                            ("action", "withdraw"),
                            ("authority", ""),
                            ("case_class", ""),
                            ("channel", ""),
                            ("follow_up", ""),
                            ("notified_at", None),
                            ("notified_by", ""),
                            ("person", ""),
                        ),
                        models.Q(
                            ("action__in", ("record", "correct")),
                            ("notified_at__isnull", False),
                            ("notified_at__lte", models.F("recorded_at")),
                            (
                                "authority__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            (
                                "case_class__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            (
                                "channel__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            (
                                "follow_up__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            (
                                "notified_by__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            (
                                "person__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                        ),
                        _connector="OR",
                    ),
                ),
                name="notification_complete_or_withdrawn",
            ),
        ),
        migrations.AddConstraint(
            model_name="rule",
            constraint=models.UniqueConstraint(
                fields=("condition", "number", "qualifier"), name="rule_number_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="rule",
            constraint=models.UniqueConstraint(
                fields=("condition", "choice"), name="rule_choice_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="rule",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "value__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    ("qualifier__in", ["", "<", ">"]),
                ),
                name="rule_value_present",
            ),
        ),
        migrations.AddConstraint(
            model_name="match",
            constraint=models.UniqueConstraint(
                fields=("code", "result_revision"), name="match_once_per_revision"
            ),
        ),
        migrations.RunSQL(RULES, REVERSE),
    ]
