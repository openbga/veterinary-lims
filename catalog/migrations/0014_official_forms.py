"""Guard optional official requirements on future test revisions. No historical rewrite.

The migration number leaves room for the independently developed catalog changes.
"""

from django.db import migrations

RULES = r"""
CREATE FUNCTION catalog_official_policy() RETURNS trigger AS $$
DECLARE
    form jsonb := NEW.content #> '{test,official_form}';
    fields jsonb := form -> 'required_fields';
    removed jsonb := NEW.content -> 'official_form_removed_from';
    prior bigint;
    nonblank text := '[^\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000]';
BEGIN
    IF form IS NULL THEN
        -- A worker predating the field will omit it on every component change.
        SELECT r.id INTO prior FROM catalog_test t
            JOIN catalog_testrevision r ON r.id = t.current_revision_id
            WHERE t.id = NEW.test_id AND r.content #> '{test,official_form}' IS NOT NULL
            FOR UPDATE OF t;
        IF prior IS NOT NULL AND (removed IS DISTINCT FROM to_jsonb(prior)
            OR (NEW.reason ~ nonblank) IS NOT TRUE)
        THEN
            RAISE EXCEPTION 'Removing official requirements needs an explicit, reasoned change.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF prior IS NULL AND removed IS NOT NULL THEN
            RAISE EXCEPTION 'Only the change to ordinary work marks the prior official revision.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (removed IS NULL AND jsonb_typeof(form) = 'object'
        AND jsonb_typeof(form -> 'number') = 'string'
        AND (form ->> 'number') ~ nonblank AND length(form ->> 'number') <= 60
        AND jsonb_typeof(form -> 'edition') = 'string'
        AND (form ->> 'edition') ~ nonblank AND length(form ->> 'edition') <= 40
        AND jsonb_typeof(form -> 'max_days') = 'number'
        AND (form ->> 'max_days') ~ '^[0-9]{1,7}$'
        AND (form ->> 'max_days')::numeric <= 3652058
        AND jsonb_typeof(fields) = 'array'
    ) IS NOT TRUE THEN
        RAISE EXCEPTION 'Incomplete official form requirements.' USING ERRCODE = 'check_violation';
    END IF;
    IF form - ARRAY['number','edition','max_days','required_fields'] <> '{}'::jsonb
        OR NOT fields <@ '["owner","client_reference","collection_premises","veterinarian",
            "accreditation","animal_identifier","description","markings","home_premises"]'::jsonb
        OR jsonb_array_length(fields) <> (SELECT count(DISTINCT x) FROM jsonb_array_elements(fields) x)
    THEN
        RAISE EXCEPTION 'Invalid official form requirements.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER catalog_official_policy BEFORE INSERT ON catalog_testrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_official_policy();
"""

DROP = """
DO $$
BEGIN
    LOCK TABLE catalog_testrevision IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_testrevision WHERE content #> '{test,official_form}' IS NOT NULL)
    THEN
        RAISE EXCEPTION 'Official form requirements exist. Keep this migration in place.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER catalog_official_policy ON catalog_testrevision;
DROP FUNCTION catalog_official_policy();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0008_panel_rules")]
    operations = [migrations.RunSQL(RULES, DROP)]
