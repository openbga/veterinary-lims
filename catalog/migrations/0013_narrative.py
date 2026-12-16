from django.db import migrations, models

CREATE = """
-- A frozen revision cannot hide a narrative line by omitting it or changing its kind.
CREATE FUNCTION catalog_narrative_revision() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT FROM jsonb_array_elements(NEW.content -> 'components') line
        LEFT JOIN catalog_component c ON c.id = (line ->> 'id')::bigint
        WHERE (c.kind = 'narrative' OR line ->> 'kind' = 'narrative')
          AND (c.test_id IS DISTINCT FROM NEW.test_id OR NOT c.is_active
               OR c.kind IS DISTINCT FROM 'narrative'
               OR line ->> 'kind' IS DISTINCT FROM 'narrative'
               OR line -> 'id' IS DISTINCT FROM to_jsonb(c.id)
               OR line ->> 'code' IS DISTINCT FROM c.code
               OR line ->> 'unit' IS NOT NULL OR line ->> 'decimals' IS NOT NULL
               OR line ->> 'choice_list' IS NOT NULL)
    ) OR EXISTS (
        SELECT FROM catalog_component c
        WHERE c.test_id = NEW.test_id AND c.is_active AND c.kind = 'narrative'
          AND (SELECT count(*) FROM jsonb_array_elements(NEW.content -> 'components') line
               WHERE line -> 'id' = to_jsonb(c.id)) <> 1
    ) THEN
        RAISE EXCEPTION 'Keep every narrative component in the revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER catalog_narrative_revision BEFORE INSERT ON catalog_testrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_narrative_revision();
"""

DROP = """
DROP TRIGGER catalog_narrative_revision ON catalog_testrevision;
DROP FUNCTION catalog_narrative_revision();
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE catalog_component, catalog_testrevision IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM catalog_component WHERE kind = 'narrative')
        OR EXISTS (SELECT FROM catalog_testrevision
                   WHERE content -> 'components' @> '[{"kind":"narrative"}]')
        OR EXISTS (SELECT FROM core_auditevent
                   WHERE object_type = 'catalog.component' AND after ->> 'kind' = 'narrative')
    THEN
        RAISE EXCEPTION 'catalog.0013_narrative cannot be unapplied while narrative components '
            'or their history exist. Run "manage.py migrate" to restore later migrations.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0012_culture_lists"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="component",
            name="component_kind_details",
        ),
        migrations.AlterField(
            model_name="component",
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
                help_text="What the result is. It never changes once saved.",
                max_length=20,
                verbose_name="Result kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="component",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("choice_list__isnull", True),
                        ("decimals__isnull", False),
                        ("decimals__lte", 6),
                        ("kind", "numeric"),
                        ("titre__isnull", True),
                    ),
                    models.Q(
                        ("choice_list__isnull", False),
                        ("decimals__isnull", True),
                        ("kind", "choice"),
                        ("titre__isnull", True),
                        ("unit__isnull", True),
                    ),
                    models.Q(
                        ("choice_list__isnull", True),
                        ("decimals__isnull", True),
                        ("kind__in", ("text", "culture", "narrative")),
                        ("titre__isnull", True),
                        ("unit__isnull", True),
                    ),
                    models.Q(
                        ("choice_list__isnull", True),
                        ("decimals__isnull", True),
                        ("kind", "titre"),
                        ("titre__isnull", False),
                        ("unit__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="component_kind_details",
                violation_error_message="Check the details for this result kind.",
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
