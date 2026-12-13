---
date: 2026-12-12
type: added
impact: high
title: Hold results and find affected reports
area: Holds
link: holds:register
---
Supervisors can pause review and release for selected orders or a test and trace recipients of earlier report versions.
Release times and date filters in Affected reports use the same laboratory time zone.
A refused review keeps your decision and reason, even if the hold ends before the page refreshes.

## Technical notes

Apply holds.0001_result_holds before starting the updated application. It installs review and release checks and preserves earlier reports. The migration cannot be reversed once hold history exists.
