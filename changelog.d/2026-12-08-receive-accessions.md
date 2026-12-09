---
date: 2026-12-08
type: added
impact: high
title: Receive accessions with their animals
area: Accessions
link: accessions:list
---
A new Accessions page under Accessioning lists the submissions the laboratory has received. Client
services, laboratory supervisors and administrators receive a submission in two steps: choose the
submitting organization and, when the animals belong to another organization, the owner or
producer organization; then give the site, the submitting veterinarian and their licence or
accreditation number, the owner's name when the owner is a person, who pays (the submitter unless
changed), the client's reference, the purpose of testing, the collection date, when, how and by
whom it was received, routine or STAT, and the clinical history. The animals are chosen from the
submitter's and the owner organization's, or recorded on the same page with Add new animal. The
accession is numbered at once, such as 26-000123: the year of receipt and a sequence that starts
again each year, with an optional prefix of up to four letters an administrator sets under
Accession numbers. It keeps a copy of each animal's species, breed, sex and age at collection.

Staff find accessions by number, client's reference or an animal's name, number or identifier, and
filter them by status, priority, organization and the days received. On the accession's page,
Correct details changes a detail with a reason and Cancel accession cancels it with a reason; the
number, the submitting organization and the animals never change, and a number is never given
twice. Each change is recorded with the values before and after; the veterinarian's licence number
and the owner's name are recorded as changed without their values. Every staff role reads
accessions; portal accounts see none yet.

## Technical notes

Migrations `accessions.0001_accessions_and_subjects` and `accessions.0002_accession_database_rules`
add the accession, subject, numbering settings and accession counter tables, and database triggers
that refuse a change to an accession's number or submitting organization, a site or veterinarian of
another organization, an animal of neither the submitter nor the owner, a change to the copy a
subject took on receipt, any change to a cancelled accession, deleting accessions, subjects or the
settings, and lowering or deleting the counter. The migrations add tables only; nothing existing
changes, and reversing either is refused, after it holds the app's tables, while any accession
row or accession history exists. The release settings digest is pinned again for the new app. The demonstration seed adds
six accessions, one STAT and one cancelled; an existing demonstration shows them after its next
reset.
