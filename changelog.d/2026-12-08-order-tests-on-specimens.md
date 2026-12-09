---
date: 2026-12-08
type: added
impact: high
title: Order tests on specimens, and each section's worklist
area: Accessions
link: accessions:worklists
---
An accession's page and each specimen's page have an Orders panel. Client services, technologists,
laboratory supervisors and administrators order tests from the test catalog on an accepted
specimen (with or without a deviation) of an open accession. The form offers the tests the catalog
offers for the animal's species that accept the specimen's type. Any other active test can be
ordered with a reason, which the order keeps and shows for a supervisor to read later. Each order
is routine or STAT and records who asked for it: the submitter on the submission form, or the
laboratory. An order keeps the test as the catalog described it when it was ordered (its revision),
and a test is ordered only once on a specimen until that order is cancelled. A test of a
retired section is not offered: it is moved to an active section first.

Client services, laboratory supervisors and administrators cancel an order with a reason before its
results are entered; the order and its reason stay in its history. A specimen with tests ordered on
it is not rejected, and its type or animal is not changed, until those orders are cancelled. The
accession's status follows its orders: it stays received while tests are ordered, and will show in
progress once results are entered on one of them.

Under Accessioning, Worklists lists each section with its open orders. A section's worklist shows
the accession, animal, specimen, test, priority and the days since the accession was received in
the laboratory's time zone, STAT first and then the oldest received, on a phone as on a desktop.
Every staff role reads orders and worklists; portal accounts see none.

## Technical notes

Callers of `order_tests` pass a list, tuple or set of catalog tests or their integer IDs.
A mapping or another unsupported collection returns a validation error on `tests`.

PostgreSQL rejects a whitespace-only reason for ordering outside the catalog's rule or cancelling
an order in every database locale.

Migrations `accessions.0005_ordered_tests` and `accessions.0006_ordered_test_database_rules` add
the ordered test table, the accession status "in progress", a partial unique index allowing one
order of a test per specimen that is not cancelled, and database triggers that keep an order's
test, revision, specimen, accession, reason and creator, keep a cancelled order as cancelled, refuse
an order on a cancelled accession or on a specimen that is not accepted, refuse rejecting a
specimen that has such an order, refuse any deletion, and refuse saving at an isolation stricter
than READ COMMITTED. Reversing either migration is refused while any record of the accessions app
or its history exists. No app is added, so the release settings digest does not change. The
demonstration seed orders tests on its accepted specimens across three sections, one STAT, one
outside the catalog's rule with its reason and one cancelled; an existing demonstration shows them
after its next reset.
