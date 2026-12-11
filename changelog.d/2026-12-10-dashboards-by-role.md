---
date: 2026-12-10
type: added
impact: high
title: Dashboards by role, starting with client services
area: Dashboard
link: dashboard
---
The dashboard is now one page per role: Administrator, Laboratory supervisor, Pathologist,
Technologist, Client services and Billing. Each answers, in this order, what needs you now, what is
at risk and, for the roles that manage the laboratory, how it is doing. If you hold more than one
role, choose the dashboard under the title. Each choice has its own address, and the dashboard
opens on your last choice. Without a choice, it opens on the first role you hold, in the order
above.

The Client services dashboard shows, as needing you now: specimens not decided yet on accessions
that are not cancelled, with the part received before today and the oldest time of receipt;
accessions with status Received and no specimen recorded; and active organizations without an
active contact. As at risk: specimens accepted with a deviation where the client is not recorded as
consulted. Under Received today: the accessions received today that are not cancelled, with the STAT
part. Each count, and each part, opens its list with the same filters, and the list shows the same
number when you open it. A figure that cannot be counted says so while the rest of the page shows. A
group with nothing in it says "Nothing waiting" or "Nothing at risk". The page gives the time the
figures were counted, and counts them again each time it opens. Queue definitions explains each
figure. Until a role's own dashboard is built, its dashboard shows the announcements and Recently
added organizations. Turnaround by section stays on every staff role's dashboard.

A new Specimens list under Accessioning, read by every staff role, lists received specimens with
their accession, animal, specimen type, time of receipt, decision, time decided and reason for
rejecting. Filter by decision (May take tests means accepted, with or without a deviation), by
whether the accession is cancelled, by the dates received and decided (the laboratory's days),
whether the client was consulted and the reason for rejecting. Search by specimen identifier,
accession number or animal. The Accessions list can now show accessions with no specimen recorded,
and leave out or show only cancelled ones.

## Technical notes

No migration. Each app declares its dashboard figures in its own `dashboard.py` with
`core.dashboards.Figure`. A figure gives its label, definition, roles or capability, group, the
list it opens as a `core.lists.ListQuery` with its filters, its parts and the field of its oldest
record. Each figure's count, parts and oldest date come from one aggregate query in its own
savepoint, counted for people who may open its list. The dashboard choice is saved as the
`dashboard.view` preference. The demonstration seed receives two more invented accessions the minute
it runs, so that every client services figure shows a count. An existing demonstration shows them
after its next reset.
