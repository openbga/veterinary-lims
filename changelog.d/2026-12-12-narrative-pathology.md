---
date: 2026-12-12
type: added
impact: high
title: Record and sign out narrative results
area: My snippets
link: results:snippets
---
Choose the full narrative or diagnoses alone for the report. An independent pathologist signs out the order with their password.

## Technical notes

Apply catalog.0013, results.0009 and reports.0007 with `manage.py migrate`. Stored narratives
and snippet history restrict rollback. Pathologists need the separate Can review and release
results capability to sign out.
