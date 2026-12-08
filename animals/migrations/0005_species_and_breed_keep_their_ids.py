"""A species and a breed keep their id, as an animal does: their history is recorded under it.

Replaces the triggers of migration 0002 with ones that also refuse a change of id; unapplying
this migration puts 0002's back, and refuses while animals or their history exist. Nothing else
changes.
"""

from django.db import migrations

from animals.migration_rules import keep_recorded_animals

SPECIES = """
CREATE OR REPLACE FUNCTION animals_species_code_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'A species keeps its id: its history is recorded under it.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A species code never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER animals_species_code_is_fixed ON animals_species;
CREATE TRIGGER animals_species_code_is_fixed
    BEFORE UPDATE OF id, code ON animals_species
    FOR EACH ROW EXECUTE FUNCTION animals_species_code_is_fixed();

CREATE OR REPLACE FUNCTION animals_breed_identity_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'A breed keeps its id: its history is recorded under it.'
            USING ERRCODE = 'check_violation';
    END IF;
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
DROP TRIGGER animals_breed_identity_is_fixed ON animals_breed;
CREATE TRIGGER animals_breed_identity_is_fixed
    BEFORE UPDATE OF id, species_id, code ON animals_breed
    FOR EACH ROW EXECUTE FUNCTION animals_breed_identity_is_fixed();
"""
# Migration 0002's functions and triggers, as they were.
PREVIOUS = """
CREATE OR REPLACE FUNCTION animals_species_code_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A species code never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER animals_species_code_is_fixed ON animals_species;
CREATE TRIGGER animals_species_code_is_fixed
    BEFORE UPDATE OF code ON animals_species
    FOR EACH ROW EXECUTE FUNCTION animals_species_code_is_fixed();

CREATE OR REPLACE FUNCTION animals_breed_identity_is_fixed() RETURNS trigger AS $$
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
DROP TRIGGER animals_breed_identity_is_fixed ON animals_breed;
CREATE TRIGGER animals_breed_identity_is_fixed
    BEFORE UPDATE OF species_id, code ON animals_breed
    FOR EACH ROW EXECUTE FUNCTION animals_breed_identity_is_fixed();
"""


class Migration(migrations.Migration):
    dependencies = [("animals", "0004_animal_database_rules")]

    operations = [
        migrations.RunSQL(SPECIES, PREVIOUS),
        # Unapplying refuses while animals or their history exist, as 0003 and 0004 do, so a
        # refused unapply stops here, before any rule is dropped.
        migrations.RunSQL(migrations.RunSQL.noop, keep_recorded_animals("0005")),
    ]
