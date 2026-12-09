---
date: 2026-12-09
type: added
impact: medium
title: External identifiers on accessions, animals and specimens
area: Accessions
link: external_ids:find
---
The External identifiers panel on accessions, animals and specimens lists the numbers other systems give them: a practice's
visit or requisition number, a referral laboratory's accession number, a state record number. Each
is recorded with its system and scheme from the laboratory's list, as written, without surrounding
spaces. Capitals and spaces are ignored when numbers are compared, and among numbers that have not
ended one system gives a number to one accession, one animal and one specimen at a time. Client
services, laboratory supervisors and administrators add, correct and end them on accessions and
specimens; on animals, so do technologists. A correction needs a reason and the history keeps the
earlier value; an ended number stays listed and can then be given to the right record. A cancelled
accession and its specimens take no new number. Laboratory supervisors keep the systems under
Reference data, External systems, retired rather than deleted. The Accessions and Animals lists find
a record by such a number, and the External identifiers page finds accessions, animals and
specimens. Choose a system and leave Search empty to list its numbers. A search containing only
spaces finds nothing. Choosing only a record kind prompts you to enter an identifier.
These are separate from an animal's own identifiers such as microchips and ear tags.
Nothing is fetched from the other systems. Every staff role reads them; portal accounts see none.

## Technical notes

Migration `external_ids.0001_external_identifiers` adds the new `external_ids` app's two tables, a
check that an identifier is on exactly one record, a partial unique index on system, kind of record
and matching key among identifiers that have not ended, and triggers that keep an identifier's
system, record and creator, freeze an ended identifier, refuse a new or corrected identifier on a
cancelled accession, keep a system's code, refuse any deletion and refuse saving at an isolation
stricter than READ COMMITTED. Database checks reject whitespace-only system names, schemes,
identifier values, matching keys and reasons for ending an identifier in every database locale.
Reversing it is refused while any system, identifier or their history
exists. No migration is added to the accessions, animals or catalog apps. A new app is added to
the settings, so the release settings digest changes. The demonstration seed adds five systems,
one retired, and seven identifiers; an existing demonstration shows them after its next reset.
