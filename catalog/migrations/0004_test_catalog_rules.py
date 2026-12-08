"""The database rules of the test catalog.

As for sections, specimen types and units (0002, whose two functions these triggers reuse): a
test's, a component's, a choice list's and a choice value's code never changes once saved, and none
of them is ever deleted. A component also stays with its test and keeps its result kind and choice
list, and a choice value stays in its list, so a result or an interval that points at one keeps
meaning the same line in every revision of its test.

A test revision is append-only: once written it is never changed or deleted, so an order or a
result made against it reads what it was made against. A test's current revision is one of its own
and never goes back to an earlier one, or to none.

catalog.lab_tests and catalog.choice_lists refuse these changes earlier, with a message; the
database refuses them whatever path makes the change (a save, queryset.update, raw SQL). reset_demo,
and the test runner's flush, empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

KEPT = (
    ("catalog_test", "test"),
    ("catalog_component", "component"),
    ("catalog_choicelist", "choice list"),
    ("catalog_choicevalue", "choice value"),
)

FUNCTIONS = """
CREATE FUNCTION catalog_component_identity_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.test_id IS DISTINCT FROM OLD.test_id THEN
        RAISE EXCEPTION 'A component stays with the test it was added to.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind IS DISTINCT FROM OLD.kind THEN
        RAISE EXCEPTION 'A component''s result kind never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.choice_list_id IS DISTINCT FROM OLD.choice_list_id THEN
        RAISE EXCEPTION 'A component''s choice list never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_choicevalue_list_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.choice_list_id IS DISTINCT FROM OLD.choice_list_id THEN
        RAISE EXCEPTION 'A choice value stays in the list it was added to.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_testrevision_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A test revision never changes and is never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_test_current_revision() RETURNS trigger AS $$
DECLARE
    revision_test bigint;
    revision_number integer;
    previous_number integer;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.current_revision_id IS NOT DISTINCT FROM OLD.current_revision_id
    THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision_id IS NULL THEN
        IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION 'A test keeps a current revision once it has one.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT test_id, number INTO revision_test, revision_number
        FROM catalog_testrevision WHERE id = NEW.current_revision_id;
    IF revision_test IS DISTINCT FROM NEW.id THEN
        RAISE EXCEPTION 'A test''s current revision is one of its own revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.current_revision_id IS NOT NULL THEN
        SELECT number INTO previous_number
            FROM catalog_testrevision WHERE id = OLD.current_revision_id;
        IF revision_number <= previous_number THEN
            RAISE EXCEPTION 'A test''s current revision never goes back to an earlier one.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
TRIGGERS = (
    "".join(
        f"""
CREATE TRIGGER {table}_code_is_fixed
    BEFORE UPDATE OF code ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_code_is_fixed('{kind}');
CREATE TRIGGER {table}_is_kept
    BEFORE DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_record_is_kept('{kind}');
"""
        for table, kind in KEPT
    )
    + """
CREATE TRIGGER catalog_component_identity_is_fixed
    BEFORE UPDATE OF test_id, kind, choice_list_id ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION catalog_component_identity_is_fixed();
CREATE TRIGGER catalog_choicevalue_list_is_fixed
    BEFORE UPDATE OF choice_list_id ON catalog_choicevalue
    FOR EACH ROW EXECUTE FUNCTION catalog_choicevalue_list_is_fixed();
CREATE TRIGGER catalog_testrevision_is_kept
    BEFORE UPDATE OR DELETE ON catalog_testrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_testrevision_is_kept();
CREATE TRIGGER catalog_test_current_revision
    BEFORE INSERT OR UPDATE OF current_revision_id ON catalog_test
    FOR EACH ROW EXECUTE FUNCTION catalog_test_current_revision();
"""
)
DROP = (
    """
DROP TRIGGER IF EXISTS catalog_test_current_revision ON catalog_test;
DROP TRIGGER IF EXISTS catalog_testrevision_is_kept ON catalog_testrevision;
DROP TRIGGER IF EXISTS catalog_choicevalue_list_is_fixed ON catalog_choicevalue;
DROP TRIGGER IF EXISTS catalog_component_identity_is_fixed ON catalog_component;
"""
    + "".join(
        f"""
DROP TRIGGER IF EXISTS {table}_is_kept ON {table};
DROP TRIGGER IF EXISTS {table}_code_is_fixed ON {table};
"""
        for table, kind in KEPT
    )
    + """
DROP FUNCTION IF EXISTS catalog_test_current_revision();
DROP FUNCTION IF EXISTS catalog_testrevision_is_kept();
DROP FUNCTION IF EXISTS catalog_choicevalue_list_is_fixed();
DROP FUNCTION IF EXISTS catalog_component_identity_is_fixed();
"""
)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_test_catalog")]

    operations = [migrations.RunSQL(FUNCTIONS + TRIGGERS, DROP)]
