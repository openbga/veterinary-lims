---
date: 2026-12-12
type: added
impact: high
title: Record existing pools and their members
area: Accessions
link: accessions:list
---
Record an external pool identifier and its members on an accession, then report the pool’s result once.
An identifier may be any printable text and is compared without capitals, spaces or punctuation.
A new pool can be recorded after a preliminary report, until a final report is released.

## Technical notes

Run `manage.py migrate` (accessions migration 0054, then the empty merge migration 0062) and
update all application workers before using pool records.
Reversal is refused while accession records or their history exist. The laboratory sets each
test’s pool member limit. A blank excludes new pool orders. Renaming a test or adding a component
preserves its limit. Report copies containing pools use format 4. Earlier test revisions, report
copies and PDFs remain unchanged.
