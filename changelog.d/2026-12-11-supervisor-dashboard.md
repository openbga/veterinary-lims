---
date: 2026-12-11
type: added
impact: medium
title: Laboratory supervisor dashboard
area: Dashboard
link: dashboard
---
The Laboratory supervisor dashboard shows where work is piling up in the sections you lead, what is
stuck at receipt and how receipt is going. Each section you lead has a row as on the Technologist
dashboard, with one more part: orders placed outside the catalog's rule, opening the worklist
filtered to them. If you lead no section, every section is shown and the page says so. At risk:
specimens not decided since before today, and deviations without client consultation.

Receipt outcomes compare this month to date with last month, each a calendar month in the
laboratory's time zone. They show specimens decided, and those rejected and accepted with a
deviation, as counts and as shares of those decided to one decimal place, with the five most used
rejection reasons. Below them, a table of the last twelve whole months has its rejected share
drawn as a line. A specimen counts in the month of its current decision, and specimens of cancelled
accessions count. Every count opens the Specimens list filtered to those dates, that decision and,
for a reason, that reason.

## Technical notes

Migration `accessions.0051_specimen_decided_at_index` adds an index on specimens' decision times;
it changes no rows. The demonstration seed receives one more invented accession in the previous
month and decides its specimens then. An existing demonstration shows it after its next reset.
