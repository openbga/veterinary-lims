---
date: 2026-12-12
type: added
impact: high
title: Receive many animals on one accession
area: Accessions
link: accessions:list
---
Preview a list of animals, receive their shared tests, enter results by column and read each animal’s report row.
An existing animal's age matches when it is exact or counts completed units (3 years at 3 years
and 2 months), and its name matches whatever the case.

## Technical notes

Run `manage.py migrate` before use. Migration `accessions.0053_many_animals` adds permanent links between receipt rows, animals and specimens, and the empty merge migration `accessions.0061` joins it to the other accession migrations. Released copies stay unchanged. Reversal is refused once accession records or their history exist.
