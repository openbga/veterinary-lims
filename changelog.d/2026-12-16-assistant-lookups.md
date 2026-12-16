---
date: 2026-12-16
type: added
impact: high
title: Let a connected assistant look up records you can open
area: Assistant access
link: assistants:settings
---
Administrators choose under **Edit assistant access** which groups of look-ups a connected AI
assistant may use: accessions and specimens, animals, orders and worklists, results and reports,
the catalog, and client organizations. Staff can then ask their assistant to find and open an
accession with its animals, specimens, receipt decisions and ordered tests, find and open an
animal, read a section's worklist, read an order's results with their intervals, flags and review,
list an accession's report versions, find a record by another system's identifier, read the test
catalog with the reference intervals in use, and find and open a client organization with its
sites. Portal accounts can list their own submissions and the released report versions of each.

Each look-up acts as the person and applies the rules of the page that shows the same record, so a
record they may not open answers as not found. Answers come in pages of at most 50 rows, and each
record carries the address of its page. Look-ups return record facts. Owner and submitter details,
premises and location identifiers, and text people wrote are separate settings, each off at the
start. **Assistant access** lists the fields every look-up returns under the settings as they
stand. The approval page names the look-ups and classes a connection will receive, and a
connection never gains more later. **Assistant activity** records the record each look-up opened
or the number of rows it returned and the classes returned, never the search or the answer.

## Technical notes

Migration `assistants.0003_lookups` adds the look-up groups and classes to the assistant policy,
the approved classes to each connection (kept unchanged by the existing database rule), and the
record, row count and classes to each activity record, with the outcome Not found. Connections
approved before this change keep only the identity question; people approve again to use
look-ups. No new dependencies.
