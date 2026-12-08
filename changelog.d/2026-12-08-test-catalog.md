---
date: 2026-12-08
type: added
impact: high
title: Keep the laboratory's test catalog
area: Tests
link: catalog:test-list
---
Two new pages under Reference data. Tests lists the tests the laboratory offers: each with a code,
a name, the section that performs it, the species it is offered for (every species when none is
chosen), the specimen types it accepts, a turnaround target as submitters read it and a note for
submitters, and the components its result reports in print order. A component is numeric, with
decimal places and a unit from the laboratory's units; a choice from one of the laboratory's lists;
or text. Choice lists keeps those lists and their values, each value with the label reports print
and whether it reports an abnormal finding. Every saved change to a test or its components is kept
as a numbered revision that never changes, which a later order will keep, and any staff member can
open an earlier revision to read the test as it was. Laboratory supervisors and administrators add,
correct and retire tests, components, lists and values; every staff role reads them, filtered by
section, species, specimen type and status. Each change is recorded with its reason.

## Technical notes

Migrations `catalog.0003_test_catalog` and `catalog.0004_test_catalog_rules` add the tables and
database triggers that refuse a change of a test's, component's, choice list's or value's id or
code, of a component's test, result kind or choice list and of a value's list; refuse deleting any
of them; refuse any change to or deletion of a test revision; keep a test's current revision its
own and never an earlier one; and, when a transaction commits, require every test it touched to
point at its newest revision. They change no existing row. Unapplying either migration is refused
while the database holds any test, component, choice list or value, or the recorded history of
one; an empty database unapplies cleanly. `setup_lab` loads no tests. The demonstration seed adds
nine tests and four choice lists. An existing demonstration shows them after its next reset, or
after `seed_demo` on a database that holds no tests and no choice lists: where the laboratory has
added either, `seed_demo` leaves the catalog as it is.
