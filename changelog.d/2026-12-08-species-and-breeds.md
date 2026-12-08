---
date: 2026-12-08
type: added
impact: high
title: Keep the laboratory's species and their breeds
area: Species
link: animals:species-list
---
A new Species page under Reference data lists the laboratory's species, each with a short code
that never changes once saved, a common and scientific name, a taxonomic group and whether animals
of it can be recorded as castrated or spayed. Laboratory supervisors and administrators add,
correct and retire species and add their breeds; every staff role reads them. A retired species or
breed stays on the records that use it and is not offered for new ones. Each change is recorded
with its reason.

## Technical notes

Migrations `animals.0001_initial` and `animals.0002_database_rules` add the species and breed
tables and database triggers that refuse a change to a species' code, a breed's species, or a
breed's code once given, and refuse deleting a species or a breed. `setup_lab` now also loads
seventeen starter species by name, attributed to the administrator it names, and needs
`--admin-username` when any starter species is missing; it never changes a species that exists and
never adds a starter whose common name the laboratory keeps, active or retired. The demonstration seed adds a few breeds per species; an
existing demonstration shows them after its next reset.
