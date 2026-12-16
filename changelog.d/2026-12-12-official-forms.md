---
date: 2026-12-12
type: added
impact: high
title: Record official paperwork for each animal
area: Tests
link: catalog:test-list
---
Supervisors and administrators can choose a test's form number, edition, required fields and
maximum time from draw to receipt. Renaming a test preserves its paperwork settings. Record the
serial and details on the accession before ordering, including orders placed through a panel.
A correction keeps the earlier entry.
Reports show the form number, edition and serial used for each order.

## Technical notes

Apply catalog 0014, accessions 0057 and reports 0012 with `python manage.py migrate`.
Stop every older writer and report builder before enabling an official test. Keep all writers
on this release or later while official records exist. An older process can omit required
checks or fail a save. Use a forward fix for existing history. The upgrade leaves previous
test revisions and report files untouched.

Audit entries for ordering and cancelling an official order keep the same declaration identifier.
