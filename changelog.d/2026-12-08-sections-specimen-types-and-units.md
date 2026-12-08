---
date: 2026-12-08
type: added
impact: high
title: Keep the laboratory's sections, specimen types and units
area: Sections
link: catalog:section-list
---
Three new pages under Reference data: Sections (a name, a code and an optional lead supervisor),
Specimen types (a name, a code, the container or tube, the coolant it travels on and whether it can
be divided) and Units (the symbol printed on reports exactly as written, a code, an optional UCUM
code and a description; control, formatting and line-separator characters are refused in a symbol).
Laboratory supervisors and administrators add, correct and retire them; every staff role reads them.
A code never changes once saved, and a retired record stays on the records that use it and is not
offered for new ones. Each change is recorded with its reason. The product ships no UCUM codes; the
laboratory fills them in.

## Technical notes

Migrations `catalog.0001_initial` and `catalog.0002_database_rules` add the new `catalog` app's
tables and database triggers that refuse a change to any section's, specimen type's or unit's code
or id and refuse deleting one. Unapplying either migration is refused, before any trigger or table
is removed, while the database holds any of these records or their recorded history; an empty
database reverses cleanly. `setup_lab` loads none of these lists. The demonstration seed adds seven
sections, nine specimen types and twelve units, one of each retired; an existing demonstration shows
them after its next reset. A unit's symbol refuses control, formatting and line-separator characters
(Unicode categories Cc, Cf, Zl and Zp).
