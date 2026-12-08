---
date: 2026-12-08
type: added
impact: high
title: Record animals and their identifiers
area: Animals
link: animal:list
---
A new Animals page under Clients lists the animals the laboratory receives specimens from. Each
animal is kept under the client organization whose patient or stock it is and gets a number such
as AN-000123 when it is recorded, which never changes. It carries a name, species, breed (from the
species' list or as written), sex, a date of birth or an estimated age with the day it was given,
colour and markings, and, for a practice's patient, the owner's name. An animal can carry any
number of identifiers, each a scheme (microchip, official animal identification number, NUES ear
tag, ear tag, tattoo, brand, registration number, the client's own, other) and its value exactly as
written, apart from spaces before or after it. Identifiers are compared by their letters and digits
only, of any script, ignoring capitals, spaces and punctuation. An official animal identification
number must be 15 digits and a microchip number 9 to 15 digits; spaces between the digits are kept.
Saving an identifier another active animal of the same organization holds asks the person to
confirm it is a different animal; if the identifier or the animals holding it change before they
save, they are asked again.

Staff find an animal by name, number or identifier, however it is spaced or punctuated, and the client
organization's page lists its animals with an Add animal action. Client services, technologists,
laboratory supervisors and administrators record and change animals; every staff role reads them.
Each change is recorded with its reason; the owner's name is not shown in the history. Animals and
identifiers are deactivated, never deleted: a wrong identifier is deactivated and the right one
added.

## Technical notes

Migrations `animals.0003_animals_and_identifiers` and `animals.0004_animal_database_rules` add the
animal, identifier and animal number counter tables, and database triggers that refuse a change to
an animal's or identifier's id, an animal's number or organization, a breed of another species, a
change to an identifier's scheme or value, deleting an animal or an identifier, and lowering or
deleting the counter. `animals.0005_species_and_breed_keep_their_ids` makes the database refuse a
change of a species' or breed's id too. Applying 0004 over animals whose breed is of another
species is refused with their count, and unapplying 0005, 0004 or 0003 is refused while animals,
identifiers or their audit events exist; these checks lock the animal tables first. The
migrations add tables and triggers only; no existing data changes. `core.numbering` gives record numbers from a
counter row locked in the saving transaction, so numbers are never reused and a rolled-back save
leaves no gap. The demonstration seed adds animals to the example organizations; an existing
demonstration shows them after its next reset.
