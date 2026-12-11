---
date: 2026-12-10
type: added
impact: high
title: Independent review of results
area: Results
link: results:review-queue
---
A complete order's results are reviewed by someone who did not enter them. Review results lists
the complete orders the reader may review, STAT first and then the longest waiting since they
were marked complete; Waiting for: Any reviewer shows every complete order. It is open to a person with a staff
role who holds the new capability Can review and release results, given to the person or to a role
group in the account administration; no role gives it, the administrator's included, and nobody
holds it until it is given. Waiting for your review, with its STAT part and the oldest time marked
complete, is on the dashboard of each holder, whatever the role, under Needs you now; Returned to
you, with the oldest return, is on the Technologist dashboard.

The review page shows the animal and specimen, every line with its value, flag, the reference
interval it was judged against and the age it was judged at, the comment, who entered or changed
the values, when the order was marked complete, earlier returns and the full history. The reviewer
accepts the results, which locks them: they change only through an amendment, and entry, the
comment and the completion are refused. Or the reviewer returns them to the entrant with a reason:
the order goes back in progress, its results page says who returned it, when and why, and Returned
results (linked from Result entry, with Returned to: You) lists it until an entrant changes what is
needed, with a reason, and marks it complete again; it then waits for review again. Each review
records who and when in the order's history.

While an order is reviewed, the collection date its results were judged on (the accession's, or the
specimen's own, also for an order on a specimen made from it) is not corrected, and its specimen is
not rejected or retyped; other details of the accession stay correctable. Someone who entered or
changed any value of an order never reviews it, also when they change a value while the review page
is open; the server refuses it, and writing the comment is not entering a value. A review page left
open while the values, the comment, the accession or the specimen change saves nothing, keeps the
decision and reason, and says what changed. If the session ends by a limit, what was typed is
offered back after signing in and is checked against the page as it stood. The demonstration's
supervisor and pathologist hold the capability: the chemistry profile is reviewed, the heartworm
antigen waits for review, and the blood count is returned to the technologist.

## Technical notes

Migrations `results.0003_review_and_completion` (tables `results_review` and
`results_ordercompletion`; the completions of orders already complete are taken from their
completion events) and `results.0004_review_database_rules`, and `accounts.0005_review_results_capability`
(the permission `accounts.review_results`, the first entry of `accounts.roles.CAPABILITIES`; a
model-state change only). Database triggers keep reviews and completions append-only and numbered
without a gap, refuse a review of an order that is not complete, at another revision than the
order's, or by the author of any revision of its results, require at commit that an order is
reviewed exactly when its latest review accepts it, refuse an order becoming reviewed any other
way, and keep a reviewed order, its results, their revisions and its comment unchanged, reading
the order under a row lock so a write and a review wait for each other whatever path writes; each
refuses an isolation stricter than READ COMMITTED. Reversing either results migration is refused
while a review, a completion or their history exists. The dashboard figures are declared in `results/dashboard.py` through
the lists' `core.lists.ListQuery` (`REVIEW_QUEUE`, `RETURNED`); Waiting for your review counts
through `measure` so that its oldest time is the queue's longest waiting.
