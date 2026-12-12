---
date: 2026-12-12
type: added
impact: high
title: Record add-on tests after receipt
area: Accessions
link: accessions:list
---
Staff can record who requested extra tests and confirm enough specimen remains. After final release, add-ons require a new final report.

## Technical notes

Run `python manage.py migrate` before reopening ordering and release. Accessions migration 0053
keeps each add-on request with its order. Reports migration 0005 prevents an interim preliminary
release after a final report and keeps new add-ons separate from amendments. Existing orders
and released reports stay unchanged. The accessions migration refuses reversal while accession
records or their history exist. The reports migration refuses reversal while add-on requests exist.
