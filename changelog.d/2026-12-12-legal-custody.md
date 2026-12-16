---
date: 2026-12-12
type: added
impact: high
title: Sign specimen transfers for legal cases
area: Accessions
link: accessions:list
---
Mark an accession as a legal case, sign transfers and corrections, and download a private PDF. Both copies show the laboratory time and UTC offset. **Correct handover** fixes a name two consecutive transfers share with one signed correction of each.

## Technical notes

Run `manage.py migrate` before serving the new pages. The custody migration adds case and
event tables. Existing accessions start unmarked. The migration refuses reversal while custody
records or their history exist. Signing requires a usable account password. The database checks
that each transfer's recipient hands over the next one when a transaction commits, so both
corrections of a handover are saved together or not at all.
