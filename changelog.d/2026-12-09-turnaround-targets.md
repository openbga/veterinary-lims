---
date: 2026-12-09
type: added
impact: high
title: Find overdue orders by section
area: Turnaround
link: turnaround:worklist
---
Follow dashboard counts to orders due today or overdue. Compare completions by test and month
of receipt using the laboratory's working week, holidays and business-day targets.

## Technical notes

Run migrations to install the turnaround calendar, test targets and first-completion records.
Once any turnaround records or audit history exist, the migration refuses reversal to preserve them.
Existing finished orders without a recorded completion time appear as unknown in monthly counts.
The target service accepts the same code spellings as the test catalog and returns a field error
for invalid or unknown codes. A holiday correction returns a validation error if the holiday is missing.
