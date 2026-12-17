---
date: 2026-12-12
type: added
impact: high
title: Review specimen retention and disposal history
area: Specimen retention
link: retention:queue
---
Technologists and supervisors can find due specimens and record dated location references and past disposal events.
Event and entry times show the laboratory’s UTC offset so staff can tell repeated clock times apart.

## Technical notes

Run `manage.py migrate` before serving this release. `retention.0001_records` adds empty tables.
`retention.0002_cancelled_records` makes PostgreSQL refuse new location entries and corrections
on cancelled accessions. Both migrations preserve existing records. Supervisors set local
classes and review each specimen against the final report. No default periods are supplied.

Reversing 0002 restores the earlier database rule. Reversing 0001 is refused while retention
records or their audit history exist. If a reversal stops there, run `manage.py migrate` again
to restore the cancellation check.
