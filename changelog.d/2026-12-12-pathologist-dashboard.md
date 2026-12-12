---
date: 2026-12-12
type: added
impact: high
title: Pathologist dashboard and case assignments
---
Pathologists can take unassigned narrative and necropsy orders or open their assigned cases
filtered by urgency and due date. The dashboard links to cases waiting on other sections.
Supervisors can assign cases, record reasons for assignment changes and set an optional
alert for necropsies with recorded findings and no released report.

## Technical notes

Run `uv run python manage.py migrate` to add the append-only assignment and deadline history.
Existing cases start unassigned. The preliminary report deadline starts unset.
