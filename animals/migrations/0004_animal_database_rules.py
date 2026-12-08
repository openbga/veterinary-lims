"""The database rules of animals, their identifiers and their number counter.

An animal keeps its id, its number and its client organization for good, its breed is always one of its
species' breeds, and it is deactivated, never deleted. An identifier keeps its id, stays with its animal and
keeps its scheme and value as written: a wrong one is deactivated and the right one added. The
counter only grows (core.numbering), so a number is never given twice. animals.services refuses
these changes earlier, with a message; the database refuses them whatever path makes the change
(a save, queryset.update, raw SQL). reset_demo, and the test runner's flush, empty the tables with
TRUNCATE, which fires no trigger.
"""

from django.db import migrations

from core.numbering import counter_rules_sql

COUNTER_CREATE, COUNTER_DROP = counter_rules_sql("animals_animalnumbercounter")

# Applied over animals recorded while only 0003 was applied, the breed rule would hold for new
# writes only: refused instead, naming how many animals break it, so they are corrected first.
CHECK_EXISTING = """
DO $$
DECLARE
    mismatched bigint := (
        SELECT count(*) FROM animals_animal AS a
        JOIN animals_breed AS b ON b.id = a.breed_id
        WHERE b.species_id <> a.species_id
    );
BEGIN
    IF mismatched > 0 THEN
        RAISE EXCEPTION
            '% animals have a breed of another species. Correct their breed or species, then '
            'apply animals.0004 again.', mismatched
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""

CREATE = """
CREATE FUNCTION animals_animal_identity_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'An animal keeps its id: its history is recorded under it.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.number IS DISTINCT FROM OLD.number THEN
        RAISE EXCEPTION 'An animal number never changes.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.client_id IS DISTINCT FROM OLD.client_id THEN
        RAISE EXCEPTION 'An animal stays with the client organization it was recorded under.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_animal_identity_is_fixed
    BEFORE UPDATE OF id, number, client_id ON animals_animal
    FOR EACH ROW EXECUTE FUNCTION animals_animal_identity_is_fixed();

CREATE FUNCTION animals_animal_breed_of_species() RETURNS trigger AS $$
BEGIN
    IF NEW.breed_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM animals_breed
        WHERE id = NEW.breed_id AND species_id = NEW.species_id
    ) THEN
        RAISE EXCEPTION 'An animal''s breed is one of its species'' breeds.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_animal_breed_of_species
    BEFORE INSERT OR UPDATE OF breed_id, species_id ON animals_animal
    FOR EACH ROW EXECUTE FUNCTION animals_animal_breed_of_species();

CREATE FUNCTION animals_identifier_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'An identifier keeps its id: its history is recorded under it.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.animal_id IS DISTINCT FROM OLD.animal_id
        OR NEW.scheme IS DISTINCT FROM OLD.scheme
        OR NEW.value IS DISTINCT FROM OLD.value THEN
        RAISE EXCEPTION 'An identifier keeps its animal, scheme and value as written.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_identifier_is_fixed
    BEFORE UPDATE OF id, animal_id, scheme, value ON animals_animalidentifier
    FOR EACH ROW EXECUTE FUNCTION animals_identifier_is_fixed();

CREATE FUNCTION animals_animal_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'An animal or its identifier is deactivated, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER animals_animal_is_kept
    BEFORE DELETE ON animals_animal
    FOR EACH ROW EXECUTE FUNCTION animals_animal_record_is_kept();
CREATE TRIGGER animals_identifier_is_kept
    BEFORE DELETE ON animals_animalidentifier
    FOR EACH ROW EXECUTE FUNCTION animals_animal_record_is_kept();
"""
DROP = """
DROP TRIGGER IF EXISTS animals_identifier_is_kept ON animals_animalidentifier;
DROP TRIGGER IF EXISTS animals_animal_is_kept ON animals_animal;
DROP FUNCTION IF EXISTS animals_animal_record_is_kept();
DROP TRIGGER IF EXISTS animals_identifier_is_fixed ON animals_animalidentifier;
DROP FUNCTION IF EXISTS animals_identifier_is_fixed();
DROP TRIGGER IF EXISTS animals_animal_breed_of_species ON animals_animal;
DROP FUNCTION IF EXISTS animals_animal_breed_of_species();
DROP TRIGGER IF EXISTS animals_animal_identity_is_fixed ON animals_animal;
DROP FUNCTION IF EXISTS animals_animal_identity_is_fixed();
"""


class Migration(migrations.Migration):
    dependencies = [("animals", "0003_animals_and_identifiers")]

    operations = [
        migrations.RunSQL(CHECK_EXISTING, migrations.RunSQL.noop),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(COUNTER_CREATE, COUNTER_DROP),
    ]
