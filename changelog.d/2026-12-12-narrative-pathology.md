---
date: 2026-12-12
type: added
impact: high
title: Record and sign out narrative results
area: My snippets
link: results:snippets
---
Choose the full narrative or diagnoses alone for the report. An independent member of the Pathologist role signs out the order with their password, and with a code when their account has an authenticator app. The administrator role alone does not sign out, and nobody signs out a narrative they entered or changed. Assistant look-ups return a narrative's diagnoses only when the laboratory allows text people wrote.

## Technical notes

Apply catalog.0013, results.0009 and reports.0007 with `manage.py migrate`. Stored narratives
and snippet history restrict rollback. Pathologists need the separate Can review and release
results capability to sign out. An administrator who signs out needs the Pathologist role as well.
