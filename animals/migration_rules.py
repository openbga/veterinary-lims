"""SQL the animal migrations share to refuse unsafe schema changes over recorded animals.

Each check first locks the animal and identifier tables ACCESS EXCLUSIVE, so a transaction that
writes to them has committed before the count is taken, and none can write until the migration's
transaction ends: what the check counted is what the migration acts on.

Waiting for those locks, a reverse migration can be chosen by PostgreSQL as a deadlock victim (a
writer holding one table and needing the other for its foreign-key check at commit). That abort
is an accepted result: the migration's transaction rolls back having dropped nothing, and the
writer commits; running the migration again counts what is there and refuses.
"""

LOCK = "LOCK TABLE animals_animal, animals_animalidentifier IN ACCESS EXCLUSIVE MODE;"


def keep_recorded_animals(migration):
    """A migration's last operation's reverse (so it runs first when the migration is unapplied):
    refuse while any animal, identifier or audit event of one exists. Unapplying would drop a
    table or the rules that guard it, and the events would attach to the animals recorded under
    the same ids once it is applied again. Empty tables pass."""
    return f"""
DO $$
DECLARE
    animals bigint;
    identifiers bigint;
    events bigint;
BEGIN
    {LOCK}
    animals := (SELECT count(*) FROM animals_animal);
    identifiers := (SELECT count(*) FROM animals_animalidentifier);
    events := (
        SELECT count(*) FROM core_auditevent
        WHERE object_type IN ('animals.animal', 'animals.animalidentifier')
    );
    IF animals + identifiers + events > 0 THEN
        RAISE EXCEPTION
            'Refusing to unapply animals.{migration}: % animals, % identifiers and % audit '
            'events of them are recorded. Their history would attach to the animals recorded '
            'after it is applied again.', animals, identifiers, events
            USING ERRCODE = 'restrict_violation';
    END IF;
END;
$$;
"""


# Applying the breed rule over animals recorded without it: refused, naming how many break it.
CHECK_BREEDS = f"""
DO $$
DECLARE
    mismatched bigint;
BEGIN
    {LOCK}
    mismatched := (
        SELECT count(*) FROM animals_animal AS a
        JOIN animals_breed AS b ON b.id = a.breed_id
        WHERE b.species_id <> a.species_id
    );
    IF mismatched > 0 THEN
        RAISE EXCEPTION
            '% animals have a breed of another species. Correct their breed or species, then '
            'apply animals.0004 again.', mismatched
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""
