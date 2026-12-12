import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

CREATE = r"""
ALTER FUNCTION results_revision_records(results_result, results_resultrevision)
    RENAME TO results_revision_records_before_narrative;
CREATE FUNCTION results_revision_records(r results_result, v results_resultrevision)
RETURNS boolean AS $$
    SELECT results_revision_records_before_narrative(r, v)
        AND v.narrative IS NOT DISTINCT FROM r.narrative
$$ LANGUAGE sql STABLE;

-- A revision must match the saved result, so validate the structure on the latter.
CREATE FUNCTION results_narrative_sections() RETURNS trigger AS $$
DECLARE
    n jsonb := NEW.narrative;
    section text;
    spaces text := E'\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0'
        || E'\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029'
        || E'\u202f\u205f\u3000';
BEGIN
    IF jsonb_typeof(n) IS DISTINCT FROM 'object' OR
       (n - ARRAY['print_mode','gross','microscopic','diagnoses','comment']) <> '{}'::jsonb
       OR (n ->> 'print_mode' IN ('full','diagnosis')) IS NOT TRUE
       OR jsonb_typeof(n -> 'diagnoses') IS DISTINCT FROM 'array'
    THEN
        RAISE EXCEPTION 'A narrative needs the recorded sections and a print choice.'
            USING ERRCODE = 'check_violation';
    END IF;
    FOREACH section IN ARRAY ARRAY['gross','microscopic','comment'] LOOP
        IF jsonb_typeof(n -> section) IS DISTINCT FROM 'string'
           OR length(n ->> section) > 2000 OR position(E'\r' in (n ->> section)) > 0
           OR (n ->> section) <> btrim(n ->> section, spaces)
        THEN
            RAISE EXCEPTION 'A narrative section keeps up to 2000 characters of text.'
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    IF length(NEW.value_text) > 2000 OR EXISTS (
        SELECT FROM jsonb_array_elements(n -> 'diagnoses') d
        WHERE jsonb_typeof(d) <> 'string' OR d = '""'::jsonb
           OR d #>> '{}' <> btrim(d #>> '{}', spaces)
           OR d #>> '{}' ~ E'[\n\r\u000b\u000c\u001c\u001d\u001e\u0085\u2028\u2029]'
    ) OR NEW.value_text IS DISTINCT FROM (
        SELECT string_agg(d, E'\n' ORDER BY i)
        FROM jsonb_array_elements_text(n -> 'diagnoses') WITH ORDINALITY AS diagnoses(d, i)
    ) THEN
        RAISE EXCEPTION 'Record the narrative diagnoses in order, one per line.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_narrative_sections BEFORE INSERT OR UPDATE ON results_result
    FOR EACH ROW WHEN (NEW.narrative IS NOT NULL) EXECUTE FUNCTION results_narrative_sections();

CREATE FUNCTION results_snippet_history() RETURNS trigger AS $$
DECLARE
    prior results_narrativesnippet;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'A snippet version is kept as written.' USING ERRCODE = 'check_violation';
    END IF;
    IF length(NEW.text) > 2000 OR length(NEW.reason) > 2000 OR NEW.title ~ E'[\n\r]' THEN
        RAISE EXCEPTION 'Check the title, text and reason of this snippet.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number > 1 THEN
        SELECT * INTO prior FROM results_narrativesnippet
          WHERE series = NEW.series AND number = NEW.number - 1;
        IF NOT FOUND OR prior.retired OR prior.owner_id <> NEW.owner_id
           OR NEW.retired IS DISTINCT FROM ((NEW.title, NEW.text) = (prior.title, prior.text))
        THEN
            RAISE EXCEPTION 'A snippet keeps one author and changes once per revision.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_snippet_history BEFORE INSERT OR UPDATE OR DELETE ON results_narrativesnippet
    FOR EACH ROW EXECUTE FUNCTION results_snippet_history();

-- The review rules have already locked the complete order and excluded every value author.
-- Check the immutable links, signer's identity, timestamp and exact current results in print order.
CREATE FUNCTION results_signout_rules() RETURNS trigger AS $$
DECLARE
    approval results_review;
    held record;
    signature core_signoff;
    document jsonb;
    facts jsonb;
    lines jsonb;
BEGIN
    IF TG_TABLE_NAME = 'accessions_orderedtest' THEN
        -- A single transaction must not replace a result or comment after writing
        -- its approval but before applying the corresponding order transition.
        SELECT * INTO approval FROM results_review
            WHERE order_id = NEW.id AND order_revision = OLD.revision AND sign_off_id IS NOT NULL;
        IF NOT FOUND THEN
            RETURN NEW;
        END IF;
    ELSE
        approval := NEW;
    END IF;
    SELECT o.test_revision_id, o.accession_id, a.revision AS accession_revision,
        a.number AS accession_number, s.code AS specimen_code,
        s.id AS specimen, s.revision AS specimen_revision, s.subject_id, t.content AS test,
        coalesce(c.revision, 0) AS comment_revision, coalesce(c.text, '') AS comment_text
    INTO held FROM accessions_orderedtest o
        JOIN catalog_testrevision t ON t.id = o.test_revision_id
        JOIN accessions_specimen s ON s.id = o.specimen_id
        JOIN accessions_accession a ON a.id = o.accession_id
        LEFT JOIN results_ordercomment c ON c.order_id = o.id
    WHERE o.id = approval.order_id;
    IF approval.decision <> 'accepted' OR NOT (
        held.test -> 'components' @> '[{"kind":"narrative"}]'::jsonb
    ) THEN
        IF approval.sign_off_id IS NOT NULL THEN
            RAISE EXCEPTION 'Only a narrative approval takes a sign-off.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO signature FROM core_signoff WHERE id = approval.sign_off_id;
    IF NOT FOUND OR signature.record_type <> 'accessions.orderedtest'
       OR signature.record_id <> approval.order_id OR signature.meaning <> 'approved'
       OR signature.signed_by_id <> approval.reviewed_by_id OR signature.signed_at <> approval.reviewed_at
       OR signature.checksum <> encode(sha256(convert_to(signature.content, 'UTF8')), 'hex')
    THEN
        RAISE EXCEPTION 'Narrative acceptance needs this order and reviewer''s Approved sign-off.'
            USING ERRCODE = 'check_violation';
    END IF;
    document := signature.content::jsonb;
    facts := document -> 'record';
    SELECT jsonb_agg(jsonb_build_object(
        'component', r.component_id, 'code', line ->> 'code', 'kind', r.kind,
        'result', r.id, 'revision', r.revision, 'author', r.changed_by_id,
        'value', r.value_text, 'not_done', r.not_done_reason, 'narrative', r.narrative
    ) ORDER BY position) INTO lines
    FROM jsonb_array_elements(held.test -> 'components') WITH ORDINALITY AS parts(line, position)
    JOIN results_result r ON r.order_id = approval.order_id
        AND line -> 'id' = to_jsonb(r.component_id);
    IF jsonb_array_length(lines) IS DISTINCT FROM jsonb_array_length(held.test -> 'components')
       OR document -> 'record_id' IS DISTINCT FROM to_jsonb(approval.order_id)
       OR document ->> 'record_type' IS DISTINCT FROM signature.record_type
       OR document ->> 'meaning' IS DISTINCT FROM signature.meaning
       OR document ->> 'signed_at' IS DISTINCT FROM
           to_char(approval.reviewed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00'
       OR document -> 'signer' IS DISTINCT FROM jsonb_build_object(
            'id', signature.signed_by_id, 'name', signature.signer_name,
            'username', signature.signer_username, 'roles', signature.signer_roles)
       OR (facts @> jsonb_build_object(
            'order_revision', approval.order_revision, 'test_revision', held.test_revision_id,
            'test_code', held.test #>> '{test,code}', 'test_name', held.test #>> '{test,name}',
            'accession', held.accession_id, 'accession_revision', held.accession_revision,
            'accession_number', held.accession_number, 'specimen_code', held.specimen_code,
            'specimen', held.specimen, 'specimen_revision', held.specimen_revision,
            'subject', held.subject_id, 'comment_revision', held.comment_revision,
            'comment', held.comment_text
       )) IS NOT TRUE OR facts -> 'lines' IS DISTINCT FROM lines
    THEN
        RAISE EXCEPTION 'The sign-off must match the order and its current result revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER results_signout_rules BEFORE INSERT ON results_review
    FOR EACH ROW EXECUTE FUNCTION results_signout_rules();

CREATE TRIGGER results_signout_transition BEFORE UPDATE OF status ON accessions_orderedtest
    FOR EACH ROW WHEN (OLD.status = 'complete' AND NEW.status = 'reviewed')
    EXECUTE FUNCTION results_signout_rules();

-- A signature on an order and the review it authorizes commit together.
CREATE FUNCTION results_signout_link() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM results_review WHERE sign_off_id = NEW.id) THEN
        RAISE EXCEPTION 'Keep the sign-off and its review together.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER results_signout_link AFTER INSERT ON core_signoff
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.record_type = 'accessions.orderedtest' AND NEW.meaning = 'approved')
    EXECUTE FUNCTION results_signout_link();
"""

DROP = """
DROP TRIGGER results_signout_link ON core_signoff;
DROP FUNCTION results_signout_link();
DROP TRIGGER results_signout_transition ON accessions_orderedtest;
DROP TRIGGER results_signout_rules ON results_review;
DROP FUNCTION results_signout_rules();
DROP TRIGGER results_snippet_history ON results_narrativesnippet;
DROP FUNCTION results_snippet_history();
DROP TRIGGER results_narrative_sections ON results_result;
DROP FUNCTION results_narrative_sections();
DROP FUNCTION results_revision_records(results_result, results_resultrevision);
ALTER FUNCTION results_revision_records_before_narrative(results_result, results_resultrevision)
    RENAME TO results_revision_records;
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision, results_narrativesnippet, results_review
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_result WHERE kind = 'narrative')
        OR EXISTS (SELECT FROM results_resultrevision WHERE kind = 'narrative')
        OR EXISTS (SELECT FROM results_narrativesnippet)
        OR EXISTS (SELECT FROM results_review WHERE sign_off_id IS NOT NULL)
    THEN
        RAISE EXCEPTION 'results.0009_narrative cannot be unapplied while narratives, snippets '
            'or their history exist. Run "manage.py migrate" to restore later migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0052_amended_reports"),
        ("catalog", "0013_narrative"),
        ("core", "0002_database_rules"),
        ("results", "0008_culture_findings"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="NarrativeSnippet",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("series", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("number", models.PositiveIntegerField(default=1, editable=False)),
                ("title", models.CharField(max_length=80)),
                ("text", models.TextField()),
                ("retired", models.BooleanField(default=False)),
                ("reason", models.TextField(blank=True)),
                (
                    "recorded_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
            ],
            options={
                "ordering": ("title", "pk"),
            },
        ),
        migrations.RemoveConstraint(
            model_name="result",
            name="result_value_of_its_kind",
        ),
        migrations.RemoveConstraint(
            model_name="result",
            name="result_kind_value",
        ),
        migrations.RemoveConstraint(
            model_name="resultrevision",
            name="resultrevision_value_of_its_kind",
        ),
        migrations.RemoveConstraint(
            model_name="resultrevision",
            name="resultrevision_kind_value",
        ),
        migrations.AddField(
            model_name="result",
            name="narrative",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="narrative",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="review",
            name="sign_off",
            field=models.OneToOneField(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.signoff",
            ),
        ),
        migrations.AlterField(
            model_name="result",
            name="kind",
            field=models.CharField(
                choices=[
                    ("numeric", "Numeric"),
                    ("choice", "Choice from a list"),
                    ("text", "Text"),
                    ("titre", "Titre"),
                    ("culture", "Culture"),
                    ("narrative", "Narrative"),
                ],
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="resultrevision",
            name="kind",
            field=models.CharField(
                choices=[
                    ("numeric", "Numeric"),
                    ("choice", "Choice from a list"),
                    ("text", "Text"),
                    ("titre", "Titre"),
                    ("culture", "Culture"),
                    ("narrative", "Narrative"),
                ],
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "numeric"),
                        models.Q(
                            ("value_decimal__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("kind", "choice"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        models.Q(
                            ("choice__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("choice__isnull", True),
                        ("kind__in", ("text", "culture", "narrative")),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                    ),
                    models.Q(
                        ("choice__isnull", True), ("kind", "titre"), ("value_decimal__isnull", True)
                    ),
                    _connector="OR",
                ),
                name="result_value_of_its_kind",
                violation_error_message="Enter a value of this line's result kind.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("kind", "narrative"), ("narrative__isnull", False), ("not_done_reason", "")
                    ),
                    models.Q(
                        ("narrative__isnull", True),
                        models.Q(
                            models.Q(("kind", "narrative"), _negated=True),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    _connector="OR",
                ),
                name="result_narrative_sections",
                violation_error_message="Only a reported narrative keeps narrative sections.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("kind__in", ["numeric", "choice", "text", "titre", "culture", "narrative"])
                ),
                name="result_kind_value",
                violation_error_message="Choose a supported result kind.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "numeric"),
                        models.Q(
                            ("value_decimal__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("kind", "choice"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        models.Q(
                            ("choice__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("choice__isnull", True),
                        ("kind__in", ("text", "culture", "narrative")),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                    ),
                    models.Q(
                        ("choice__isnull", True), ("kind", "titre"), ("value_decimal__isnull", True)
                    ),
                    _connector="OR",
                ),
                name="resultrevision_value_of_its_kind",
                violation_error_message="Enter a value of this line's result kind.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("kind", "narrative"), ("narrative__isnull", False), ("not_done_reason", "")
                    ),
                    models.Q(
                        ("narrative__isnull", True),
                        models.Q(
                            models.Q(("kind", "narrative"), _negated=True),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_narrative_sections",
                violation_error_message="Only a reported narrative keeps narrative sections.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("kind__in", ["numeric", "choice", "text", "titre", "culture", "narrative"])
                ),
                name="resultrevision_kind_value",
                violation_error_message="Choose a supported result kind.",
            ),
        ),
        migrations.AddField(
            model_name="narrativesnippet",
            name="owner",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddConstraint(
            model_name="narrativesnippet",
            constraint=models.UniqueConstraint(
                fields=("series", "number"), name="narrative_snippet_version"
            ),
        ),
        migrations.AddConstraint(
            model_name="narrativesnippet",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "text__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "title__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                ),
                name="narrative_snippet_text",
            ),
        ),
        migrations.AddConstraint(
            model_name="narrativesnippet",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("number", 1), ("reason", ""), ("retired", False)),
                    models.Q(
                        ("number__gt", 1),
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="narrative_snippet_change_reason",
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
