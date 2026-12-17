---
date: 2026-12-12
type: added
impact: high
title: Share reports and record deliveries
area: Report deliveries
link: reports:deliveries
---
Name additional portal recipients for future report versions and track which mail and fax deliveries staff still need to record. A recipient that is no longer available gets no copy and the release says why, and a copy sent before a revocation can still be recorded. A connected assistant's portal look-ups show a recipient the same report versions and status as its portal pages.

## Technical notes

Run `python manage.py migrate` before serving this release. Migration `reports.0006_report_recipients`
keeps existing versions and notices under their original access rules. It cannot be reversed
once recipient or delivery history exists. Update all release workers before adding recipients.
