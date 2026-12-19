"""Database rules installed by imports.0001: nothing is changed or deleted; a mapping's line is
one of its test's, a file is read with a mapping of its run's test, and a value imported is for an
order on that run and names the result revision of its own order and line."""

CREATE = """
CREATE FUNCTION imports_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Result file mappings and imported files are kept as recorded.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'imports_mappingline' THEN
        IF NOT EXISTS (
            SELECT FROM imports_mapping m JOIN catalog_component c ON c.test_id = m.test_id
            WHERE m.id = NEW.mapping_id AND c.id = NEW.component_id
        ) THEN
            RAISE EXCEPTION 'A mapping reads only the lines of its own test.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'imports_resultfile' THEN
        IF NOT EXISTS (
            SELECT FROM imports_mapping m JOIN runs_run r ON r.test_id = m.test_id
            WHERE m.id = NEW.mapping_id AND r.id = NEW.run_id
        ) THEN
            RAISE EXCEPTION 'A file is read with a mapping of its run''s test.'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF TG_TABLE_NAME = 'imports_importedvalue' THEN
        IF NOT EXISTS (
            SELECT FROM imports_resultfile f JOIN runs_position p ON p.run_id = f.run_id
            WHERE f.id = NEW.file_id AND p.order_id = NEW.order_id AND p.removed_at IS NULL
        ) THEN
            RAISE EXCEPTION 'An imported value is for an order on its file''s run.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (
            SELECT FROM results_resultrevision v JOIN results_result r ON r.id = v.result_id
            WHERE v.id = NEW.revision_id AND r.order_id = NEW.order_id
                AND r.component_id = NEW.component_id
        ) THEN
            RAISE EXCEPTION 'An imported value names the revision of its own order and line.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER imports_append_only BEFORE INSERT OR UPDATE OR DELETE ON imports_mapping
    FOR EACH ROW EXECUTE FUNCTION imports_append_only();
CREATE TRIGGER imports_append_only BEFORE INSERT OR UPDATE OR DELETE ON imports_mappingline
    FOR EACH ROW EXECUTE FUNCTION imports_append_only();
CREATE TRIGGER imports_append_only BEFORE INSERT OR UPDATE OR DELETE ON imports_resultfile
    FOR EACH ROW EXECUTE FUNCTION imports_append_only();
CREATE TRIGGER imports_append_only BEFORE INSERT OR UPDATE OR DELETE ON imports_resultfileblob
    FOR EACH ROW EXECUTE FUNCTION imports_append_only();
CREATE TRIGGER imports_append_only BEFORE INSERT OR UPDATE OR DELETE ON imports_importedvalue
    FOR EACH ROW EXECUTE FUNCTION imports_append_only();
"""

DROP = """
LOCK TABLE imports_mapping, imports_resultfile, core_auditevent IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM imports_mapping) OR EXISTS (SELECT FROM imports_resultfile)
       OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'imports.%') THEN
        RAISE EXCEPTION 'Keep the result file mappings, the imported files and their history.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER imports_append_only ON imports_importedvalue;
DROP TRIGGER imports_append_only ON imports_resultfileblob;
DROP TRIGGER imports_append_only ON imports_resultfile;
DROP TRIGGER imports_append_only ON imports_mappingline;
DROP TRIGGER imports_append_only ON imports_mapping;
DROP FUNCTION imports_append_only();
"""
