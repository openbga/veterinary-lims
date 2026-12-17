---
date: 2026-12-12
type: added
impact: high
title: Receive and report on animal groups
area: Groups
link: animal:group-list
---
Under **Clients**, open **Groups** to record a herd, flock, pen, tank, lot or other group
at a client’s premises. Give it one species and, if known, a production class. Changes need
a reason. Earlier accessions keep the group and premises details recorded at receipt. If an
active group of the organization already has the name at that premises, the form names it and
saves only when you confirm this is a different group.

On **Receive accession**, select the group and its collection premises. Record the numbers in
the group, affected and dead. Leave an unknown count blank. A zero means none were reported.
**Correct details** can change those counts, with a reason, until a final report is released.
Choose the group when recording a specimen. Its number and name identify the group on labels,
worklists and reports. Portal access still follows the submitting organization and site, and an organization a report
is shared with sees the group once a shared version names it. Assistant look-ups of an accession
give the group's number and name as received.

## Technical notes

Run `manage.py migrate` before starting the updated application. Migration
`animals.0006_animal_groups` adds client groups. Migration `accessions.0052_group_subjects`
adds a group choice and exact counts to accession subjects. Migration
`reports.0021_group_count_corrections` lets the database accept a corrected count while the
accession has no final report; it rewrites no rows and is reversible. Existing animal records and
released report copies need no conversion. Replace all application workers before recording
groups. Once group records exist, roll back only to a build that can read group subjects and
format 2 reports. The accessions migration refuses reversal while
accession records or history exist. The animals migration also protects group records,
numbers and history.
