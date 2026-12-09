---
date: 2026-12-09
type: added
impact: high
title: Enter results with species reference intervals
area: Results
link: results:worklists
---
Technologists, pathologists, laboratory supervisors and administrators enter results on an ordered
test, from Result entry (each section's list of open orders, STAT first and then the oldest
received) or from the Results panel on the accession's page. There is one line for each component
of the test as it was ordered: a number kept exactly as typed, with `<` or `>` before it when the
value lies below or above what the method measures; a value chosen from the component's list; or
text. A line not done keeps the reason instead of a value, and the order takes a comment.

A number is compared, when it is saved, with the reference interval for the animal's species, sex,
breed and age on the collection day, as the accession copied them. The result keeps which interval
it was, its limits and its unit, and shows low or high when the value lies outside it; a value
equal to a limit lies within. A value after `<` or `>` is flagged only when every value it allows
lies outside the interval. A result for which no interval matches says so, and an interval kept in
another unit is not compared. Entry refuses a number it would have to round, a decimal comma, an
exponent, a plus sign and other scripts' digits, and says what to change.

The entrant marks the order complete once every line has a value or the reason it was not done.
Changing a saved value, before or after completion, needs a reason; the earlier value is kept and
the order's results page shows the history of every value with who changed it, when and why. A
page left open while someone else saves the order, or while a unit or a list value is corrected in
the catalog, saves nothing and keeps what was typed. The order moves to in progress with its first
result, and the accession with it. Every staff role reads results; portal accounts see none.

## Technical notes

A new app, `results`, with migrations `results.0001_results` and
`results.0002_result_database_rules`: result lines, their revisions and the comment on an order.
Database triggers keep a result's order, component and first entry, refuse any deletion, keep
revisions append-only and numbered without a gap, check at commit that a result's values are those
of its latest revision, check that a line belongs to the order's test revision with its kind, unit
and list, and refuse saving at an isolation stricter than READ COMMITTED. Reversing either migration
is refused while any result, revision, comment or their history exists. The app is added to
`INSTALLED_APPS`, so the release settings digest changes. The demonstration seed enters invented
values, marked as demonstration values, on its example orders; an existing demonstration shows them
after its next reset.
