"""The database rules of species and breeds.

A species' code never changes once saved, a breed stays with the species it was added to, a
breed's code never changes once given (an empty code may be filled in once), and neither is ever
deleted: it is retired instead, so its id and the history recorded under it keep naming it.
animals.services refuses the changes earlier, with a message, and nothing in the application
deletes; the database refuses them whatever path makes the change (a save, queryset.update, raw
SQL), so a code a record or a code map points at keeps meaning the same species or breed.
reset_demo, and the test runner's flush, empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION animals_species_code_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A species code never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_species_code_is_fixed
    BEFORE UPDATE OF code ON animals_species
    FOR EACH ROW EXECUTE FUNCTION animals_species_code_is_fixed();

CREATE FUNCTION animals_breed_identity_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.species_id IS DISTINCT FROM OLD.species_id THEN
        RAISE EXCEPTION 'A breed stays with the species it was added to.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.code <> '' AND NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A breed code never changes once given.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_breed_identity_is_fixed
    BEFORE UPDATE OF species_id, code ON animals_breed
    FOR EACH ROW EXECUTE FUNCTION animals_breed_identity_is_fixed();

CREATE FUNCTION animals_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A species or breed is retired, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_species_is_kept
    BEFORE DELETE ON animals_species
    FOR EACH ROW EXECUTE FUNCTION animals_record_is_kept();
CREATE TRIGGER animals_breed_is_kept
    BEFORE DELETE ON animals_breed
    FOR EACH ROW EXECUTE FUNCTION animals_record_is_kept();
"""
DROP = """
DROP TRIGGER IF EXISTS animals_breed_is_kept ON animals_breed;
DROP TRIGGER IF EXISTS animals_species_is_kept ON animals_species;
DROP FUNCTION IF EXISTS animals_record_is_kept();
DROP TRIGGER IF EXISTS animals_breed_identity_is_fixed ON animals_breed;
DROP FUNCTION IF EXISTS animals_breed_identity_is_fixed();
DROP TRIGGER IF EXISTS animals_species_code_is_fixed ON animals_species;
DROP FUNCTION IF EXISTS animals_species_code_is_fixed();
"""


class Migration(migrations.Migration):
    dependencies = [("animals", "0001_initial")]

    operations = [migrations.RunSQL(CREATE, DROP)]
