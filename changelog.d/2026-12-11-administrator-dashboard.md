---
date: 2026-12-11
type: added
impact: medium
title: Administrator dashboard
area: Dashboard
link: dashboard
---
The Administrator dashboard shows whether the scheduled jobs and the email the laboratory relies on
are running. As needing you now: scheduled jobs whose last run failed, with the oldest last success
among them; email notices that failed, with those waiting to be retried beside them; and
announcements showing now. The first two open the Scheduled jobs page, which shows the same counts,
and the third opens Announcements filtered to Showing. As at risk: the scheduler's state in words
with its time: running, not started since a given time, or never run. An administrator chooses
the other roles' dashboards as anyone with several roles does. The Administrator dashboard no
longer shows Recently added organizations.

## Technical notes

The demonstration seed adds one failed email notice, marked with the error `DemonstrationFailure`.
An existing demonstration shows it after its next reset.
