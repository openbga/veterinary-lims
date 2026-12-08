---
date: 2026-12-08
type: added
impact: high
title: Specimens, their condition on receipt and rejection
area: Accessions
link: accessions:list
---
An accession's page has a Specimens panel. Client services, technologists, laboratory supervisors
and administrators record each specimen of an open accession: the animal, the specimen type, the
number of containers, and its own collection date where it differs from the accession's. It takes
an identifier from the accession number and its place on the accession, such as 26-000123-1, which
is never given again, also after a rejection or a cancellation. Receipt records the coolant as
found and any container problems (broken, leaked, unlabelled, wrong tube) and decides the
specimen: accepted; accepted with a deviation, with the deviation, whether the client was consulted
and asked for testing to go ahead, and a statement for the report naming the results it may
affect; or rejected with a reason from the laboratory's list and a note. A specimen can wait for
its decision; only an accepted one will take tests.

Each specimen has its own page with its history. Client services, laboratory supervisors and
administrators correct a specimen with a reason, its decision included; the history keeps every
earlier value. A cancelled accession takes no specimen and its specimens are not changed.
Laboratory supervisors keep the rejection reasons under Reference data, Rejection reasons: a code
that never changes and the wording the report prints, retired rather than deleted. The product
ships no reasons. Every staff role reads specimens and reasons; portal accounts see none.

## Technical notes

Migrations `accessions.0003_specimens_and_rejection_reasons` and
`accessions.0004_specimen_database_rules` add the specimen and rejection reason tables and database
triggers that keep a specimen's identifier, place, accession and creator, refuse a place that is
not after every place given on its accession, a specimen of another accession's animal, any
specimen written on a cancelled accession, a change to a reason's code and any deletion, and refuse
saving at an isolation stricter than READ COMMITTED. The migrations add tables only; reversing
either is refused while any specimen, rejection reason or their history exists. No app is added,
so the release settings digest does not change. The demonstration seed adds five rejection reasons
and specimens of every decision on its accessions; an existing demonstration shows them after its
next reset.
