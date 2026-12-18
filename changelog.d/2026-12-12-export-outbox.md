---
date: 2026-12-12
type: added
impact: high
title: Track and resend local report exports
area: Export outbox
link: exports:outbox
---
Administrators can enable local report exports, check each handoff and resend the original files with a reason.

## Technical notes

Run `manage.py migrate` before serving the new release. The exports migration adds protected
history and file storage in PostgreSQL. Reversal is refused once records or history exist.
Keep running `manage.py run_scheduled_jobs` for initial handoffs and retries. The new job is
`dispatch_exports`. Targets start disabled. Earlier reports and demonstration releases stay
out of the queue. No files are transmitted to another system.
