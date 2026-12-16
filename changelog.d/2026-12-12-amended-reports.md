---
date: 2026-12-12
type: added
impact: high
title: Amend a released report
area: Accessions
link: accessions:list
highlight: true
---
Supervisors can reopen selected results or correct report details, or withdraw an amendment opened in error. Clients can read the amendment and download every earlier version.

## Technical notes

Run `python manage.py migrate` before starting the updated application. The accessions and
reports migrations add the Amended status, accession-specific names, amendment and withdrawal
history and PostgreSQL checks on reopening, correction, withdrawal and release. The amendment
includes calculations that use a selected input. A corrected species requires a fresh assessment
of affected titres. Amended JSON uses `vl.report-data/2` for the earlier report number, reason and
changed items. Earlier JSON files, results CSV columns and released PDFs stay unchanged.
Keep these migrations once there are amendments. A rollback of the accessions migration requires
an empty accessions app and no accession history.
