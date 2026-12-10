---
date: 2026-12-10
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
text. A line not done keeps the reason instead of a value. The order's comment is written on its
own page, linked from the order's results and the entry page; a change needs a reason and keeps
the earlier text, and it never changes the results or their order.

A number is compared, when it is saved, with the reference interval for the animal's species, sex,
breed and age on the collection day, as the accession copied them. The result keeps which interval
it was, its limits and its unit, and shows low or high when the value lies outside it; a value
equal to a limit lies within. A value after `<` or `>` is flagged only when every value it allows
lies outside the interval. A result for which no interval matches says so, and an interval kept in
another unit is not compared. Entry refuses a number it would have to round, a decimal comma, an
exponent, a plus sign and other scripts' digits, and says what to change.

The entrant marks the order complete once every line has a value or the reason it was not done;
that first completion is the time Turnaround counts against the order's due date.
Changing a saved value, before or after completion, needs a reason; the earlier value is kept and
the order's results page shows the history of every value with who changed it, when and why. An
entry page left open while someone else saves the order's results, or while a unit or a list value
is corrected in the catalog, saves nothing, keeps what was typed and shows what changed; a comment
page left open while someone else changes the comment does the same, with their text shown above
yours. The order moves to in progress with its first result, and the accession with it. The
completion page shows the age each number was judged at. Every staff role reads results; portal
accounts see none. What is typed on the entry and completion pages is not kept when the session
ends; enter it again after signing in. What is typed on the comment page is offered back.

## Technical notes

A new app, `results`, with migrations `results.0001_results` and
`results.0002_result_database_rules`: result lines, their revisions, the comment on an order, and
the reference interval each number was judged against (a foreign key to
`catalog.ReferenceInterval`, which can then no longer be deleted). Database triggers keep a
result's order, component and first entry, refuse any deletion, keep revisions append-only and
numbered without a gap, require each revision to record its result as written (the first entry's
included, however many commit together), check that a number equals the number its text writes,
that a copied unit symbol or choice label is the record's when written, and that the copy of the
reference interval (its revision, limits, unit and demonstration mark) is the interval's when
written, check that a line belongs to the order's test revision with its kind, unit and list, and
refuse saving at an isolation stricter than READ COMMITTED. For a person who may enter results on
an order that takes them, the entry page's form may post as many fields as its order's lines need,
up to a fixed cap
(`core.request_limits.FIELD_LIMITS`); every other form and caller keeps
`DATA_UPLOAD_MAX_NUMBER_FIELDS`. Reversing either migration is refused while any result,
revision, comment or their history exists. The app is added to `INSTALLED_APPS`, so the release
settings digest changes. The demonstration seed enters invented values, marked as demonstration
values, only on the example orders it placed in the same run, each example whole or not at all,
judged against the catalog seed's invented intervals, one of them with no interval that matches;
an existing demonstration shows them after its next reset.
