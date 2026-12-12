---
date: 2026-12-12
type: added
impact: high
title: Share reports and record deliveries
area: Report deliveries
link: reports:deliveries
---
Name additional portal recipients for future report versions and track which mail and fax deliveries staff still need to record.

## Technical notes

Run `python manage.py migrate` before serving this release. Migration `reports.0006_report_recipients`
keeps existing versions and notices under their original access rules. It cannot be reversed
once recipient or delivery history exists. Update all release workers before adding recipients.
