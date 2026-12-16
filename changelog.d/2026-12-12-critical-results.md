---
date: 2026-12-12
type: added
impact: high
title: Track critical results and calls
area: Critical results without a call
link: results:critical-results
---
Find results beyond the laboratory's critical limits and record exactly which revisions you gave by telephone or in person. On a phone, the order links in the call log have larger tap targets.

## Technical notes

Apply catalog.0011_critical_limits and results.0007_critical_results first. Existing intervals have no critical limits and earlier results keep their flags. Replace every older result writer before enabling critical limits. PostgreSQL refuses incomplete comparisons even for an unflagged value. After activation, roll back only to a compatible application version. Reversal cannot discard limits, saved comparisons or call history.
