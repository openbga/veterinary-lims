---
date: 2026-12-12
type: added
impact: high
title: Compare monthly laboratory indicators
area: Dashboard
link: dashboard
highlight: true
---
Supervisors and administrators can check workload, receipt decisions, turnaround and amended reports. Open a count for its records.
Turnaround counts each order by its first completion and open orders past their due day as late, and shows those not yet due.

## Technical notes

Run `python manage.py migrate` before updating the application and scheduler. Keep the indicators
migration once counts or their history exist. The turnaround migration dates the two
historical examples only during creation of a fresh sealed demonstration. It leaves existing
orders unchanged. The first `close_indicators` run saves the last
twelve full months using current records, calendar and targets. Later runs fill gaps. A supervisor
can count a month again with a reason. Earlier counts stay available.
