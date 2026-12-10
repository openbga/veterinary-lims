# OpenBGA Veterinary LIMS roadmap

This roadmap lists what OpenBGA Veterinary LIMS has built, what comes Next and Later in the order
the project intends to build it, and what is only being explored. It has no dates, and the order can
change as laboratories use the software. Reviewed 2026-12-08.

[Product scope](product.md) describes what the application does and plans to do, and
[workflows](workflows.md) how staff and clients use it.

## What the planned work claims

OpenBGA Veterinary LIMS records what people did and refuses steps taken out of order. It does not
make a laboratory accredited, compliant, certified, approved or validated, and no planned item
should be read, built or described that way. Where an item cites a standard or rule, it names the
clause the record supports, never a claim that the laboratory meets it.

Animal records are not human patient records. Animal owners, producers and submitting
veterinarians are still people: hold only the contact details the work needs, and keep them out of
email notices, logs and audit payloads. Everything in the repository, the demonstration, tests and
screenshots is synthetic.

Reference intervals, breakpoints, reportable-disease lists, retention periods, turnaround targets
and prices are the laboratory's settings. The product ships none as a default, and the
demonstration's values are marked as such. A proposal, or a rule not yet in force, is named as such.

## How work is taken from this list

Each item is one journey a person can complete. A Basis line names the rule or standard behind it,
and [Sources](#sources) gives the texts and the dates they were read. Read the cited text again
before building; items that say so rest on a text read only second-hand or in part.

An item is ready when everything under "Depends on" is built and it has no "Skip until" line.

- Take the first ready item in Next, then in Later. Never take an Exploring item.
- "Skip until" means the item waits for something only the maintainers or a real laboratory can
  supply: a decision, real-world input, a licence, new spending or new access. Skip it.
- Where an [open decision](#open-decisions) has a default, build to the default.

An item is done when what it delivers works on the public demonstration with synthetic data, at
desktop and phone widths and in both themes. It also needs:

- the server checking who may do each step, and an audit event for each change;
- tests, a browser journey, page help, a changelog entry and demonstration records that show it.

Things under "Leaves out" are not part of the item. Where a port is named, read the sibling's code
from its Git ref, take the mechanism and rewrite the domain; do not copy another product's
vocabulary or rules. When an item ships, move it to Built in the same change, and update
[product scope](product.md) and [workflows](workflows.md) where they mark it planned.

## Built

| Area | What is in place |
| --- | --- |
| Application shell | Sidebar navigation, a dashboard frame, lists with filters, saved layouts and page sizes, dialogs and forms that work on a phone with a thumb bar and 44 px targets, and light and dark themes |
| Laboratory profile | The laboratory's name, address, contacts, logo, certificates and a retention statement, kept by an administrator |
| Accounts and sign-in | Staff and client portal accounts, with closed sign-up. Authenticator sign-in with recovery codes, which a rule can require. Password rules, limits on failed sign-ins, session limits with a warning, a list of each person's sessions, sign-in history and compromised-password marking. Deactivation records what the account held. Optional single sign-on through the laboratory's OpenID Connect provider for staff accounts their owner linked; the provider creates no account and gives no roles |
| Roles and capabilities | Staff roles Administrator, Laboratory supervisor, Technologist, Pathologist, Client services and Billing, checked on the server. Capabilities are explicit grants to a person or group, with an optional last day |
| Client organizations | Organizations of a veterinary laboratory's kinds (practices, producers, animal owners, agencies, shelters, zoos, research institutions, referring laboratories), with account numbers, sites (clinics, premises, offices, collection sites), contacts with responsibilities, and a timeline |
| Client portal | Portal accounts that belong to one organization, with access to the whole organization or to listed sites and an optional last day |
| Species and breeds | The laboratory's species, each with a code that never changes once saved, a common and an optional scientific name, a taxonomic group and whether it uses the neutered sex values. Each species' breeds, with an optional code. The sex values (male, female, castrated male, spayed female, unknown) and age units (days, weeks, months, years). A starter list of seventeen common species loaded by `setup_lab`. Retired species and breeds stay on records and are not offered for new ones |
| Sections, specimen types and units | The laboratory's sections, with an optional lead supervisor. Specimen types, with their container or tube, the coolant they travel on and whether they can be divided. Units, with the symbol printed on reports exactly as written, an optional UCUM code the laboratory fills in and a description. Each has a code that never changes once saved, and is retired instead of deleted and no longer offered for new records |
| Animals and their identifiers | Animals kept under a client organization, numbered `AN-000123` from a counter that never reuses a number. Each has a name, species, breed, sex, a date of birth or an estimated age with the day it was given, colour and markings and, for a practice's patient, the owner's name. Any number of identifiers are stored exactly as written (microchip, official animal identification number checked to be 15 digits, NUES and other ear tags, tattoo, brand, registration number, the client's own). Search by name, number or identifier. A duplicate identifier within an organization asks for confirmation. The client's page lists its animals, which are deactivated, never deleted |
| Test catalog | Orderable tests with a code that never changes, a name, a section, the species each is offered for (every species when none is chosen), the specimen types it accepts, a turnaround target as text and a note for submitters. Each test has components, the lines a result reports, in print order: numeric with a unit and decimal places, a choice from a list the laboratory keeps, or text. Every saved change is kept as a numbered revision that never changes, so orders and results keep what they were made against. Tests, components, choice lists and their values are retired instead of deleted. Every staff role can read the catalog, filtered by section, species and specimen type |
| Accessions with their animals | Client services or a supervisor receives each submission as an accession and numbers it at once (`26-000123`: a two-digit year and a sequence that starts again each year, with an optional prefix of up to four letters an administrator sets) from a counter that never gives a number twice. It records the submitting organization, site and veterinarian with a licence or accreditation number, the owner or producer (an organization or a name), the bill-to organization, the client's reference, the purpose of testing, the collection date, when, how and by whom it was received, routine or STAT, and the clinical history. Its animals are chosen from the submitter's or the owner's, or recorded on the same page, each with a copy of its species, breed, sex and age at collection. The list has filters and search; corrections and cancellation need a reason |
| Code maps | Maps from the laboratory's species, breeds, specimen types, tests, test components, units and result choices (and organisms, by code, until they have a list) to a code in an external code system (LOINC, SNOMED CT, UCUM, a NAHLN value set or any system the laboratory names). Each map has the display text, the release it comes from and the days it is in use. A map points at the record by its code (`DOG/BEAGLE`, `CBC/WBC`, `POS-NEG/POS`), so it can be added before the record exists and survives its retirement. At most one map of a record and system is in use on any day. Maps are ended, never deleted; an end can be given or moved only to today or later, and never removed. Corrections need a reason and apply to every day the map is in use. A CSV the laboratory prepares can be imported, previewed row by row, all rows or none. A list shows records not yet mapped in a system. Every staff role reads maps; supervisors and administrators keep them. The product ships no terminology content, and the demonstration's invented maps are marked |
| Reference intervals | Reference intervals for numeric components, kept by a supervisor. Each has a species and, optionally, a sex (Male and Female include castrated and spayed animals), an age range from a lower age to under an upper age in days, weeks, months or years, and a breed. Low and high limits are kept exactly as typed, and either can be open. Each also has the component's unit, the source as the laboratory writes it, the first day in use and an optional end. The most specific matching interval applies, in a written order (breed, then age range, then sex). The database refuses two intervals that would match the same animal equally. A preview shows which interval applies for a species, sex, age, breed and day. Only the source and the end change, with a reason; intervals are ended, never deleted. The product ships none, and the demonstration's are invented and marked |
| Specimens, condition on receipt and rejection | Client services, technologists or a supervisor record the specimens of an accession's animals. Each has its type, number of containers and, where it differs, its own collection date. It is identified as the accession number and its place (`26-000123-1`), never given again. The coolant as found and container problems on arrival are recorded. The receipt decision is one of: accepted; accepted with a deviation (the text, whether the client was consulted and asked for testing to go ahead, and the statement the report prints); rejected, with a reason from the laboratory's list (kept by a supervisor) and a note; or not decided yet. Corrections need a reason and keep every earlier value. A cancelled accession takes no specimens and keeps its own. The database keeps identifiers and places fixed and refuses deletion. They support ISO/IEC 17025:2017 §7.4.2 and §7.4.3 |
| Order tests on specimens | Client services, technologists or a supervisor order tests from the catalog on an accepted specimen of an open accession. A test is offered where it applies to the animal's species and accepts the specimen type; outside that it needs a reason, kept for a supervisor. Each order is routine or STAT, records who asked (the submitter on the form, or the laboratory) and keeps the test revision it was made against. A specimen has one open order of a test at a time. Client services or a supervisor can cancel an order with a reason before results. A specimen with open orders cannot be rejected or retyped. Each section's worklist shows its open orders with the accession, animal, specimen, priority and days since receipt in the laboratory's zone, on a phone and a desktop. The accession's status follows its orders: received while tests are ordered, in progress once one has results |
| External identifiers on accessions, animals and specimens | Identifiers that other systems give the laboratory's records (a practice's visit or requisition number, a referral laboratory's accession number, a state record number) on accessions, animals and specimens. Each has its system and scheme from the laboratory's list (kept by a supervisor, retired rather than deleted), is stored as written without surrounding spaces, and is compared ignoring capitals and spaces. The database holds one value from a system to one record of each kind at a time. The roles that change the record can add, correct (with a reason; the history keeps the earlier value) and end identifiers. A cancelled accession takes none. Records are found from the Accessions and Animals lists and a Find by identifier page. Nothing is fetched from the other system |
| Premises on client sites | On a client site of kind premises: a premises identification number, checked as seven letters and digits with its check character (ISO 7064 MOD 37,36, as the APHIS technical reference works it), and a location identifier of six or eight characters starting with a State or Tribal code. Each is unique among the organization's active sites. The collection premises is chosen on an accession at receipt and through corrections with a reason. It is a premises site of the submitting or the owner organization, and fixed once the accession is cancelled. The report prints the site's name and both numbers (Release preliminary and final reports). The demonstration's invented numbers are marked wherever they are shown |
| Specimen labels and scanning | A PDF of labels for an accession's specimens at the laboratory's label size (2 × 1 inches until a supervisor sets another), one label to a page. Each label has the specimen identifier as text, as a Code 128 barcode and as a QR code (the identifier only), the animal's name and number and the specimen type. The staff who record specimens print and reprint labels with a number of copies. Every print is recorded with who, when, which specimens and how many copies. A rejected specimen or a cancelled accession gets no label. A Scan page opens the specimen by its exact identifier from a keyboard-wedge scanner, from typing or, where the browser can read codes, from a phone's camera |
| Turnaround targets and overdue work | A working week and named holidays for the laboratory, and business-day targets by test code. Overdue and due-today queues by section, with dashboard counts. Turnaround counts by test for each month of receipt. Supervisors and administrators maintain the calendar and targets. All staff can follow a dashboard count to its orders |
| Enter results with species reference intervals | Technologists, pathologists and supervisors enter results from each section's list of open orders or the accession's page. An order has a line for each component of the test as ordered: a number kept exactly as typed with an optional `<` or `>`, a value from the component's list, text, or "not done" with a reason. A comment on the order has its own page and revision. A number is judged when saved against the reference interval for the animal's species, sex, breed and age on the collection day, as the accession copied them, and keeps that interval's limits and unit with a low or high flag. A result with no matching interval says so, and one in another unit is not compared. The entrant marks the order complete when every line has a value or a reason, and turnaround counts that first completion. Every save of a line is kept as a numbered revision; a change needs a reason and keeps the earlier value in the order's history. The database keeps revisions append-only and a result equal to its latest revision |
| Audit and access records | An attributed, append-only change history with request identifiers. Access records of what a person opened. Sign-offs that keep exactly what was signed, with a checksum |
| Platform | Page help on every page, announcements, What's new and the changelog. Attachments are inspected and given a checksum. Scheduled jobs run by one command, with an email outbox that retries. A synthetic demonstration with a reset |
| Release checks | Linting, formatting, unit and browser tests, migration and deployment checks, page-help coverage, static analysis, a dependency audit and a secrets scan on every pull request |

## Why this order

Next builds one complete journey before anything is widened: a client and its animals, an accession
with specimens, ordered tests, results entered against species reference intervals, independent
review, a versioned report, the client reading it in the portal, an email notice, and an amendment
when a released result was wrong. The demonstration then shows a working laboratory.

The dashboards by role come straight after result entry, because every person who signs in lands on
the dashboard. After that, an item that records a new kind of work adds its figures to the
dashboards of the roles that act on it. The portal home, laboratory indicators, and pathologist and
billing dashboards follow the items whose work they count.

Later widens the journey in the order the research found laboratories need it:

- Shared ordering and specimen work: panels, add-ons and derived specimens.
- Result kinds: titres, calculated values, critical results, microbiology, pathology and necropsy.
- Bench work: runs, controls and instrument files.
- Groups of animals and pooled specimens, referral, billing, delivery to more than the submitter,
  and intake from clients. "Submission requests from the portal" completes the first version.
- Regulatory and programme work: reportable conditions, official tests, staff authorization,
  retention and custody.
- Interfaces: the export outbox first, then the interfaces that wait for a partner.

## Next

### Dashboards by role, starting with client services

- **Delivers:** one dashboard page for each role, answering in order what needs the person now, what
  is at risk and, for roles that manage it, how the laboratory is doing. A person with several role
  dashboards chooses one under the title; each choice is a link with its own address
  (`?view=supervisor`), and the last choice is kept in their saved preferences. Without one, the page
  shows the first role the person holds from: Administrator, Laboratory supervisor, Pathologist,
  Technologist, Client services, Billing.
- **How a figure works:** the app that owns a list declares each figure once: its label, a
  one-sentence definition shown in Queue definitions, the roles whose dashboard shows it, its group,
  the queryset the linked list builds for the same filters, its parts (a subset with its own count
  and link, such as STAT or received before today) and the date of its oldest record. The count links
  to that list with the filters applied, and the list shows the same number at the moment of reading.
  One test checks this for every declared figure on the demonstration seed.
- **Rules for figures:** a figure is counted only for a person who may open its list, through the
  list's own scope rules, and is absent when its app is switched off. A figure whose query fails reads
  "Could not be counted" while the rest of the page shows, each figure in its own savepoint. A group
  of zeros says "Nothing waiting" or "Nothing at risk". The dateline gives the time the figures were
  counted. A figure's count, parts and oldest date come from one aggregate query, counted on each
  request and not cached, and a test holds each role's page to a fixed number of queries. Status is
  given as text and an icon, never by colour alone.
- **Specimens list:** a Specimens list under Accessioning, read by every staff role. It shows the
  specimen identifier (the link), accession, animal number and name, specimen type, received,
  decision, decided and rejection reason. Filters cover the decision (with "may take tests" for
  accepted and accepted with a deviation), whether the accession is cancelled, received and decided
  dates, client consulted and rejection reason. Search covers specimen identifier, accession number
  and animal. The Accessions list gains a filter for accessions with no specimen.
- **Client services dashboard:** needing the person now: Specimens not decided yet (receipt decision
  "not decided yet", accessions not cancelled, with the part received before the laboratory's today
  and the oldest time of receipt); Accessions with no specimen (status Received, none recorded, with
  the oldest time of receipt); and the built Active organizations without an active contact. At risk:
  Deviations without client consultation (specimens accepted with a deviation, accessions not
  cancelled, client not recorded as consulted). Also Received today (accessions received on the
  laboratory's today, not cancelled, with the STAT part). Recently added organizations stays on this
  dashboard only.
- **Until the other role dashboards exist:** a role without its own dashboard item shows the
  announcements and Recently added organizations. A panel another item has put on the dashboard stays
  on every staff role's page until a role's item moves it. Page help, the interface
  standards and the demonstration seed are updated so that each figure shows a count.
- **Basis:** AAVLD Requirements, version 2018-07, §5.8.3 and §5.8.4 (departures from specified
  conditions recorded at receipt; the client consulted before proceeding and the discussion
  recorded); ISO/IEC 17025:2017 §7.4.3, via the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Specimens, condition on receipt and rejection; Order tests on specimens.
- **Port from:** the built dashboard (`core/views.py` `_queue`, a count and the oldest date in one
  aggregate; `tests/test_dashboard.py`, the count equal to the list's); OpenBGA Biorepository
  `specimens/dashboard.py` (queues declared by the app that owns the list).
- **Leaves out:** a dashboard builder; per-person arrangement of figures; real-time updates; export
  to business-intelligence tools; comparison between laboratories; forecasts; accepted specimens
  with nothing ordered, since no step closes such a specimen and the count would only grow; telling
  clients about rejected specimens.

### Bench dashboard for technologists

- **Delivers:** the Technologist dashboard, which a Pathologist also sees until the Pathologist
  dashboard is built. It answers what to pick up next and where work is piling up. No performance
  figures.
- **Needing the person now:** one row per active section with open orders (ordered or in progress, on
  accessions not cancelled; the orders its worklist shows), each with its STAT part and its oldest
  order as days since receipt, counted as the worklist counts them. The count opens the section's
  worklist, and the STAT part opens it filtered to STAT. Rows with STAT orders come first, then by
  the oldest. Sections with no open orders fold into one line that opens Worklists. Then Specimens not
  decided yet, as the client services dashboard defines it.
- **When turnaround is built:** each row also carries its overdue and due-today parts, in place of the
  panel that item puts on the dashboard. Whichever item is built second makes the move.
- **Demonstration:** the seed gives open orders to at least two sections, one of them STAT.
- **Depends on:** Dashboards by role, starting with client services.
- **Leaves out:** assigning technologists to sections (Staff authorization by section and test
  orders the rows by a person's authorizations); counts per person.

### Laboratory supervisor dashboard

- **Delivers:** the Laboratory supervisor dashboard. It answers where work is piling up in the
  sections the person leads, what is stuck at receipt and how receipt is going.
- **Needing the person now:** one row per section the person leads, as on the bench dashboard, with
  one more part: orders placed outside the catalog's rule, opening the worklist filtered to them. A
  person who leads no section sees every section, and the page says so.
- **At risk:** Specimens not decided since before today (the received-before-today part of Specimens
  not decided yet), and Deviations without client consultation, as the client services dashboard
  defines it.
- **How the laboratory is doing:** Receipt outcomes for the current month to date beside the previous
  whole month, each a calendar month in the laboratory's time zone: specimens decided (the workload),
  and specimens rejected and accepted with a deviation, each as a count and as a share of specimens
  decided to one decimal place, with the five most used rejection reasons and their counts. A
  specimen counts in the month of its current decision, so a corrected decision counts once, in the
  month of the correction. Specimens of cancelled accessions count. A month with none decided shows
  no share. Under it, the last twelve whole months appear as a table, with the rejected share drawn
  as a line from the same table. Every count opens the Specimens list filtered to that decision,
  those dates and, for a reason, that reason. Counts are made on request from the indexed decision
  times.
- **When turnaround is built:** the section rows carry the overdue and due-today parts.
- **Demonstration:** the seed has decided specimens in this month and the last, at least one rejected
  and one deviation without consultation.
- **Basis:** ASVCP Guidelines: Principles of Quality Assurance and Standards for Veterinary
  Clinical Pathology, version 3.0 (2019), Section 2, Table 2 (workload and suboptimal samples
  counted at least monthly); AAVLD Requirements, version 2018-07, §4.12.2 g (changes in the volume
  and type of work as an input to management review); ISO/IEC 17025:2017 §8.9.2 h, via the FDA and
  Vet-LIRN white paper (2022).
- **Depends on:** Bench dashboard for technologists.
- **Leaves out:** targets for the shares, which are the laboratory's; receipt outcomes by section,
  since specimens are decided before a section takes them; complaints and client feedback (a
  complaint log is being explored).

### Administrator dashboard

- **Delivers:** the Administrator dashboard. It answers whether the scheduled jobs and email the
  laboratory relies on are running, with no performance figures. An administrator chooses the other
  roles' dashboards as any person with several roles does.
- **Needing the person now:** Scheduled jobs that failed (jobs whose last run failed, with the oldest
  last success) and Email notices that failed (notices with status Failed, with the part waiting to be
  retried), both opening the Scheduled jobs page, whose own counts are the same. Also Announcements
  showing now, opening the Announcements list filtered to Showing.
- **At risk:** the scheduler's state as the Scheduled jobs page works it out (running, not started
  since a given time, or never run), in words with its time.
- **Demonstration:** the seed has one failed notice.
- **Depends on:** Dashboards by role, starting with client services.
- **Leaves out:** account figures, which stay in Accounts & roles with its own filters; server
  health, which belongs to whoever deploys.

### Independent review of results

- **Delivers:** a review queue of complete orders for holders of the capability Can review and
  release results. The reviewer sees the values, flags, intervals, comments and history, and either
  accepts the order or returns it to the entrant with a reason. Each review records who and when.
- **Rules:** someone who entered or changed any value of an order cannot review it, and the server
  refuses it. A reviewed order is locked: its values change only through an amendment.
- **Dashboard:** Waiting for your review (complete orders whose values the person neither
  entered nor changed, with the STAT part and the oldest time marked complete) opens the review queue.
  It is needing the person now on the dashboard of each holder of the capability, whatever the role.
  Returned to you (orders returned to the person who entered them and not yet complete again, with the
  oldest return) is on the Technologist dashboard.
- **Basis:** ISO/IEC 17025:2017 §6.2.6 (personnel authorized for reviewing and authorizing results),
  via the FDA and Vet-LIRN white paper (2022); NAHLN Quick User Guide (results are
  messaged when "final and verified").
- **Depends on:** Enter results with species reference intervals; Bench dashboard for technologists.
- **Port from:** the rule that a reviewer is not the entrant in OpenBGA QM LIMS
  `analytical/services.py` (the idea, not the code, which rests on manufacturing roles and PIN
  signatures).
- **Leaves out:** authorization by section or test (Staff authorization by section and test); the
  password at review ([open decision](#open-decisions) 3); automatic verification, which is not
  planned.

### Release preliminary and final reports

- **Delivers:** a report for each accession, released in numbered versions (`26-000123-R1`,
  `26-000123-R2`) by a holder of Can review and release results. Staff read and download every
  version from the accession.
- **Preliminary and final:** a version is preliminary while some ordered tests are not yet reviewed,
  and lists them as pending. It is final when every order is reviewed or cancelled and every specimen
  is accepted or rejected, and it names the preliminary versions it replaces.
- **Frozen copy:** a version is a frozen copy of what it reports and a PDF made from it, with its
  SHA-256 checksum. It never changes.
- **What the PDF carries:** the laboratory's name and address; the report number and page numbers on
  every page; the submitter, owner, and animals with species, breed, sex and age; specimens with
  collection and receipt dates; rejected specimens and deviation statements; each test with its
  values, units, intervals and flags; comments; who reviewed and released; the version and what it
  replaces; the collection premises with its premises identification number and location identifier
  as `accessions.selectors.collection_premises` gives them; and a clear end of report.
- **Dashboard:** adds Reviewed, not yet released (accessions with a reviewed order that no released
  version reports, with the oldest review, opening the Accessions list filtered to them) to the
  dashboards that show Waiting for your review. From then on Deviations without client consultation
  counts only accessions with no final version.
- **Basis:** AAVLD Requirements, version 2018-07, §5.10.8 (interim reports uniquely identified,
  listing tests completed and pending; the final report references the interim reports it replaces);
  ISO/IEC 17025:2017 §7.8.2.1 (report content) and AAVLD Requirements 2021 §5.10.2.3 (unique
  identification on each page and a clear end of report), via the FDA and Vet-LIRN white paper
  (2022).
- **Depends on:** Independent review of results.
- **Port from:** OpenBGA Environmental LIMS `reporting/models.py` (`Report`, `ReportVersion`,
  `ReportFile`) and `reporting/pdf.py` (a PDF from a frozen copy that fetches nothing from outside);
  OpenBGA QM LIMS `reporting/models.py` (immutable versions with a checksum).
- **Leaves out:** amendments (Amended reports); report recipients other than the submitter; a
  machine-readable copy; images; narrative pathology sections; signatures with the password.

### Reports in the client portal

- **Delivers:** in the client portal, a list of the accessions the portal account may see: its
  organization's accessions as submitter, narrowed to its sites when its access is narrowed. Each row
  shows number, client reference, animals, date received and status. Each accession offers its
  released report versions to read and download, with the current one marked and replaced ones marked
  as replaced.
- **Rules:** nothing unreleased is shown. Each download is an access record. Another organization's
  accession answers as not found. On a phone the list reads as stacked rows and a report opens in
  one tap.
- **Depends on:** Release preliminary and final reports.
- **Port from:** OpenBGA Environmental LIMS `reporting/portal_views.py` (every query starts from the
  signed-in client).
- **Leaves out:** recipients other than the submitter; invoices; submitting requests; results shown
  as data on the page instead of in the report.

### Client portal home with work and reports

- **Delivers:** a portal home that answers what is new from the laboratory and what is still there,
  above the organization's details, sites and contacts. Each count is one row and one tap on a phone,
  and opens the portal's accession list with a filter the list gains for it.
- **New reports:** accessions with a report version released in the last 30 days that this portal
  account has not downloaded, by its access records. Zero reads "No new reports".
- **At the laboratory:** accessions not cancelled with no final version, with the part that has a
  preliminary version and the oldest date received. Zero reads "Nothing at the laboratory".
- **Who sees what:** both counts cover only the accessions the account may see under the portal's
  rules ([open decision](#open-decisions) 4), narrowed to its sites when its access is. An account
  with no access in force sees neither count and reads that the laboratory has not given it access to
  any work. No animal name, owner name or result is shown on the home page.
- **Performance and demonstration:** two aggregate queries, held by a query-count test. Both
  demonstration portal accounts show both counts.
- **Depends on:** Reports in the client portal.
- **Port from:** the built portal scope (`clients/portal.py` `current_access` and `portal_sites`).
- **Leaves out:** specimens the laboratory rejected, until the maintainers decide whether the portal
  shows receipt decisions before a report is released ([open decision](#open-decisions) 11);
  invoices (Invoices in the client portal adds them); requests (Submission requests from the portal
  adds them); turnaround figures for the client.

### Report-ready email notices

- **Delivers:** when a version is released, an email notice through the outbox. It goes to each
  portal account of the submitting organization that may see the accession and has not turned the
  notice off, and to contacts with the Results and reports responsibility who have an email address.
  The notice names the laboratory, the accession number and the client's reference, and links to the
  portal. It carries no result, animal name or owner name.
- **Demonstration:** email stays off, and notices show as not sent.
- **Depends on:** Reports in the client portal.
- **Port from:** the built outbox (`jobs/outbox.py`, `jobs/registry.py` `NOTICE_TOPICS`).
- **Leaves out:** the report attached to the email ([open decision](#open-decisions) 5); text
  messages; fax.

### Amended reports

- **Delivers:** an amendment of a released accession, opened by a supervisor with a reason. The
  results it names are reopened for correction, each correction keeping the original value. Details
  of the accession and its animals can be corrected with a reason too. Corrected orders are reviewed
  again by someone who did not correct them.
- **The amended version:** the next version is released as an amended report, headed "Amendment to
  report" with the number it replaces and the reason. The replaced version stays readable by staff and
  in the portal, marked as replaced. The report-ready notice says a report was amended.
- **Basis:** ISO/IEC 17025:2017 §7.5.2 (original and amended data kept, with the date, what changed
  and who) and §7.8.8.2 (amendments to an issued report only as a further document identified as an
  amendment), via the FDA and Vet-LIRN white paper (2022); AAVLD Requirements, version
  2018-07, §5.10.9 (a supplement references the original report).
- **Depends on:** Report-ready email notices.
- **Leaves out:** telling recipients other than the submitter; lists of reports affected by a
  problem (Holds on results and affected reports).

### Monthly laboratory indicators

- **Delivers:** a Laboratory indicators page for Laboratory supervisors and Administrators, opened
  from the supervisor dashboard, with the figures a laboratory brings to management review. Each
  indicator is a table with a column for each of the last twelve whole months (the laboratory's
  calendar months in its time zone) and one for the current month to date, with a line drawn from
  the table. Every number opens the records behind it.
- **Indicators:** Workload: accessions received, specimens decided and orders reviewed, by section
  where an order has one. Receipt outcomes, as the supervisor dashboard defines them; the dashboard
  then shows only the current month's rejected and deviation shares, each a link to this page.
  Turnaround: orders finished by their due day as a share of finished orders with a known completion
  and a target, by section and by month of receipt, as Turnaround targets and overdue work counts
  them. Amended reports: amended versions as a share of the report versions released in the month,
  by month of release.
- **Counting rules:** cancelled orders, orders of cancelled accessions and cancelled accessions are
  left out of workload and turnaround. The page help defines each numerator, denominator and clock.
  The scheduled jobs store a whole month's figures when they close the month, using the calendar and
  targets in force then, so a later change to a target does not rewrite it. A supervisor can count a
  closed month again with a reason, and the earlier figures are kept. The current month is counted
  on request.
- **Demonstration:** the seed gives each indicator at least two months.
- **Basis:** ASVCP Guidelines, version 3.0 (2019), Section 2, Table 2 (workload, suboptimal
  samples and turnaround monitored at least monthly) and Section 12, Table 2 (reports delivered
  outside the turnaround time and amended reports as quality indicators); AAVLD Requirements,
  version 2018-07, §4.12.2; ISO/IEC 17025:2017 §8.9.2, as reproduced in the FDA and Vet-LIRN white
  paper (2022).
- **Depends on:** Amended reports; Turnaround targets and overdue work; Laboratory supervisor
  dashboard.
- **Leaves out:** targets for the indicators, which the laboratory keeps in its quality records;
  complaints, proficiency results and quality control; comparison with other laboratories; a
  statement that any figure meets a requirement.

## Later

### Panels

- **Delivers:** panels kept by a supervisor, each with a code, a name, the tests it orders and the
  species it is offered for. Ordering a panel on a specimen orders each of its tests at once, and the
  order shows which panel they came from. A test of a panel can be cancelled on its own with a reason.
- **Depends on:** Order tests on specimens.
- **Leaves out:** reflex rules that order a test from a result; panel prices (Price lists and charges
  on accessions).

### Add-on tests after receipt

- **Delivers:** a test added to an accepted specimen after receipt. The record shows who asked, how
  (telephone, email, portal message) and when, and the staff member who checked that enough specimen
  is left. An add-on on an accession whose final report is released reopens it, and the next version
  is a final report that names the version it replaces.
- **Basis:** AAVLD Requirements, version 2018-07, §5.10.10 (a new report references the one it
  replaces).
- **Depends on:** Order tests on specimens; Amended reports.
- **Leaves out:** requests for add-ons from the portal; charging for them.

### Aliquots, blocks, slides and other derived specimens

- **Delivers:** specimens made from a specimen (an aliquot, a tissue cassette or block, a slide, a
  culture isolate, a nucleic acid extract). Each has an identifier that extends its parent's
  (`26-000123-1.2`), its kind and the date made. Tests can be ordered on a derived specimen. The
  lineage shows on each specimen and prints where the report lists specimens.
- **Basis:** ISO/IEC 17025:2017 §7.4.2 (identification kept when items are subdivided), as
  reproduced in the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Specimens, condition on receipt and rejection.
- **Leaves out:** storage locations; how much of a specimen is left.

### Titre results

- **Delivers:** a titre result kind for serology: the component's dilution series, the endpoint
  entered as a dilution (`1:640`) and kept as its reciprocal, results above or below the series, and
  an interpretation (positive, negative, suspect) from cutoffs the laboratory sets by species. Titres
  print as dilutions.
- **Depends on:** Enter results with species reference intervals.
- **Leaves out:** paired-serum comparison; serovar panels beyond one component per serovar.

### Calculated results

- **Delivers:** a calculated component worked from other components of the same order by a formula a
  supervisor writes from a fixed set of operations (sum, difference, product, ratio), with the
  rounding it uses. It is recalculated when an input changes, and the formula with its inputs shows at
  entry, at review and in the order's history.
- **Basis:** ISO/IEC 17025:2017 §7.11.6 (calculations and data transfers checked), as reproduced in
  the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Enter results with species reference intervals.
- **Port from:** OpenBGA Environmental LIMS `analytical/calculations.py` and `analytical/worksheets.py`
  (a calculation worked again from its stored inputs).
- **Leaves out:** formulas across orders or accessions; free-form expressions.

### Critical results and the call log

- **Delivers:** critical limits on reference intervals. A result past one is marked critical at entry
  and listed until a call is recorded. A call log on the accession covers any result given by
  telephone or in person: to whom, by whom, when, what was given and whether it was read back.
- **Dashboard:** adds Critical results without a call (results marked critical with no call
  recorded, with the oldest time marked) as at risk on the Technologist and Laboratory supervisor
  dashboards, opening the list of critical results.
- **Depends on:** Enter results with species reference intervals; Laboratory supervisor dashboard.
- **Leaves out:** paging or text alerts; deadlines for calls, which are the laboratory's procedure.

### Cultures and isolates

- **Delivers:** a culture result kind: growth or no growth. For growth, it records the isolates, each
  a derived specimen numbered from the culture, with an amount of growth (the laboratory's scale) and
  an identification from the laboratory's organism list. The identification is entered once it is
  done and replaced later only with a reason. A preliminary report can show growth before
  identification. The laboratory keeps its organism list with codes of its own.
- **Depends on:** Enter results with species reference intervals; Aliquots, blocks, slides and other
  derived specimens.
- **Port from:** OpenBGA QM LIMS `analytical/isolates.py` (isolates and identifications, a later
  identification replacing the current one with a reason; the idea, not its manufacturing rules).
- **Leaves out:** susceptibility (next item); instrument identification files; a shipped organism
  list.

### Antimicrobial susceptibility

- **Delivers:** a susceptibility order on an isolate with the laboratory's panel of drugs. Each drug
  has a measured value (MIC or zone diameter) and an interpretation (susceptible, intermediate,
  susceptible-dose dependent, resistant, or none) worked from a breakpoint table the laboratory
  enters by species, organism group, drug and body site, with its document and edition. The
  breakpoint used is kept with each result, and the report has a table per isolate.
- **Basis:** CLSI VET01S, 7th edition (2024), is the laboratory's reference where it uses CLSI
  veterinary breakpoints. Its tables are licensed and are not shipped.
- **Depends on:** Cultures and isolates.
- **Leaves out:** shipped breakpoints; stewardship tiers or drug suppression rules; instrument files.

### Narrative pathology reports and pathologist sign-out

- **Delivers:** a narrative result kind for cytology, histopathology and similar work. It has gross
  description, microscopic description, diagnoses (one per line) and a comment, a choice between a
  full report and a diagnosis only, and text snippets a pathologist keeps.
- **Sign-out:** a pathologist signs out with a sign-off (meaning Approved, the password entered
  again), which serves as the review. The section prints in the report with the pathologist's name.
- **Depends on:** Release preliminary and final reports; Aliquots, blocks, slides and other derived
  specimens.
- **Port from:** the built sign-offs (`core/signoffs.py`).
- **Leaves out:** coded diagnoses; images (next item); body diagrams; dictation.

### Images on results and reports

- **Delivers:** images attached to an order (inspected and given a checksum, never changed), each
  with a caption, and the ones chosen print in the report. Other files can be attached for staff only.
- **Depends on:** Narrative pathology reports and pathologist sign-out.
- **Port from:** the built attachments (`attachments/services.py`, `attachments/inspection.py`).
- **Leaves out:** whole-slide images and viewers; image editing.

### Necropsy cases

- **Delivers:** a necropsy order on a body. The prosector records gross findings, and a preliminary
  report of gross findings is available. Tissues are taken as derived specimens and sent to other
  sections as orders on the same accession. The body's disposition (cremation, disposal, return) is
  recorded with the date. The final report gathers the sections' results with the pathologist's
  summary.
- **Depends on:** Narrative pathology reports and pathologist sign-out.
- **Leaves out:** weight-based disposal fees; forensic procedures (Legal cases and chain of custody).

### Pathologist dashboard

- **Delivers:** the Pathologist dashboard, replacing the bench dashboard a pathologist sees until
  then. It answers which case to sign out next, which cases nobody has taken and which wait on other
  sections.
- **Assignment:** narrative and necropsy orders gain an assigned pathologist, set by a supervisor or
  by a pathologist taking the case, recorded with who and when.
- **Needing the person now:** Your cases (open narrative and necropsy orders assigned to the person,
  not signed out, with the STAT part and the oldest receipt); Cases nobody has taken (open narrative
  and necropsy orders with no assigned pathologist); and Waiting for your review where the person
  holds the capability.
- **At risk:** Your cases waiting on other sections (the person's cases whose accession has open
  orders in another section, with the part where only one such order is open); and Necropsies without
  a preliminary report (necropsy orders with gross findings recorded and no released version on the
  accession after the hours the laboratory sets; the row is absent until a supervisor sets them).
- **Lists and turnaround:** each count opens the Accessions list or a worklist with a filter it gains
  for it. When Turnaround targets and overdue work is built, Your cases carries its overdue and
  due-today parts.
- **Demonstration:** the seed has an assigned case, an unassigned one and a necropsy waiting on
  another section.
- **Depends on:** Necropsy cases; Bench dashboard for technologists.
- **Leaves out:** counts or turnaround per pathologist; case distribution rules; workload units.

### Runs and plate layouts

- **Delivers:** a run that gathers open orders of one test for a set-up day, with the instrument used
  as text and the operator. For plate tests it holds a layout of wells with orders and controls. A run
  sheet as CSV and PDF is used to set up the instrument, and results are entered from the run.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `analytical/run_lists.py` and `analytical/run_sequences.py`;
  OpenBGA QM LIMS `analytical/plates.py` for the plate idea.
- **Leaves out:** controls and acceptance (next item); an equipment register; scheduling of set-up
  days.

### Run controls and acceptance

- **Delivers:** controls on a run, with the ranges the laboratory sets for each control material. The
  run is accepted or rejected by someone other than its operator, with a reason when rejected. Results
  from a rejected run cannot be reviewed and are entered again on a new run.
- **Dashboard:** adds Runs waiting for acceptance (runs with results whose operator is not the
  person, with the oldest) to the Technologist dashboard, opening the list of runs filtered to them.
- **Depends on:** Runs and plate layouts; Independent review of results.
- **Port from:** OpenBGA Environmental LIMS `analytical/qc.py` (the evaluation pattern only).
- **Leaves out:** multi-rule control statistics and charts; reagent lots.

### Result file import with saved mappings

- **Delivers:** results read from an instrument or plate-reader file (CSV, tab-separated or XLSX).
  A mapping is saved per test: separator, decimal mark, header row, which column holds the specimen or
  well and which the value, and long or wide layout. A preview shows what each row will set and why a
  row is refused, then the import is committed. The original file is stored with its checksum, and
  each result shows the file and row it came from.
- **Depends on:** Runs and plate layouts; Enter results with species reference intervals.
- **Port from:** OpenBGA Environmental LIMS `analytical/import_profiles.py`,
  `analytical/importing.py` and `analytical/workbook_import.py`; OpenBGA QM LIMS
  `core/file_imports.py` and `analytical/rawdata.py`.
- **Leaves out:** instrument protocols (Delimited file channel from the Interface Engine); vendor
  presets.

### Herds, flocks, pens and tanks as subjects

- **Delivers:** a group record under a client organization at a premises (kind herd, flock, pen,
  tank, lot or other, species, production class), chosen on an accession as its subject. The
  accession records the number in the group, affected and dead. Specimens and results belong to the
  group, and the report prints group results.
- **Basis:** NAHLN HL7 Implementation Guide v5.0 ("patient" may be a single animal or a group such
  as a herd or flock).
- **Depends on:** Premises on client sites.
- **Leaves out:** group-level summaries across many animals; mixed species in one group.

### Many animals on one accession

- **Delivers:** many animals added to an accession at once from rows pasted or uploaded as CSV
  (identifier or tube number, and optionally name, sex, age), all of one species, with one specimen
  each and the same tests ordered for all. A preview names the refused rows, then the import is
  committed. Results are entered down a column, and the report prints one row per animal.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `dataimport/importing.py` (a preview run inside a
  rolled-back transaction, then all rows or none).
- **Leaves out:** animals of several species in one upload.

### Pooled specimens

- **Delivers:** a pooled specimen made from specimens of several animals of one accession, up to the
  pool size the test allows. A result is entered on the pool, and the report lists each pool with its
  members.
- **Depends on:** Many animals on one accession; Aliquots, blocks, slides and other derived
  specimens.
- **Leaves out:** automatic retesting of a positive pool's members, which staff order.

### Referral to another laboratory

- **Delivers:** a register of referral laboratories, and an order marked as referred with the
  laboratory, shipping date and tracking number. A send-out list shows referred orders. When the
  referral laboratory's results come back, its accession number and report are attached, and its
  results are entered against the order and printed with the name of the laboratory that performed
  them.
- **Dashboard:** adds to the Client services dashboard Referred, not shipped (referred orders
  with no shipping date, with the oldest) as needing the person now, and Referrals without results
  (shipped referred orders with no results after the days the laboratory sets for the referral
  laboratory, absent until one is set) as at risk. Both open the send-out list filtered to them.
- **Depends on:** Order tests on specimens; Release preliminary and final reports; Dashboards by
  role, starting with client services.
- **Port from:** OpenBGA Environmental LIMS `receipt/subcontracts.py` and
  `receipt/subcontract_models.py`.
- **Leaves out:** electronic exchange with the referral laboratory; referral fees.

### Price lists and charges on accessions

- **Delivers:** price lists with an effective date, kept by billing. They hold prices for tests and
  panels, an accession fee, a STAT surcharge and other fees the laboratory names.
- **Charges:** charge lines are written on the accession as tests are ordered, at the price then in
  effect, to the bill-to organization. Manual charges and credits need a reason. Charges become ready
  to invoice when the final report is released.
- **Depends on:** Panels; Referral to another laboratory.
- **Port from:** OpenBGA Environmental LIMS `commercial/pricing.py`.
- **Leaves out:** taxes; payments; programme-funded testing rules.

### Invoices

- **Delivers:** invoices per bill-to organization for a period billing chooses, gathering ready
  charges. An invoice is issued as a frozen copy with a number (`INV-000123`) and a PDF. Credit notes
  can be raised against an issued invoice. Nothing issued is changed.
- **Depends on:** Price lists and charges on accessions.
- **Port from:** OpenBGA Environmental LIMS `commercial/invoices.py` and `commercial/invoice_pdf.py`.
- **Leaves out:** payments, balances and statements, late fees and credit holds, which stay in the
  laboratory's accounting system.

### Billing dashboard

- **Delivers:** the Billing dashboard, replacing the announcements and organizations a billing
  account sees until then. It answers what is ready to invoice, what was missed and what will stop
  an invoice.
- **Needing the person now:** Ready to invoice (charge lines that are ready and on no issued invoice,
  with the number of bill-to organizations, the total amount and the oldest day ready); and Final with
  no charges (accessions with a final version and no charge line other than credits, with the oldest
  release).
- **At risk:** Ready charges without a billing contact (ready charges whose bill-to organization is
  inactive or has no active contact with the Billing responsibility).
- **How billing is doing:** invoices and credit notes issued in the current month to date and in the
  previous whole month, as counts and amounts. Amounts are exact decimals in the laboratory's
  currency.
- **Lists and demonstration:** each count opens the list of charges, the Accessions list or the Client
  organizations list with a filter it gains for it. The seed has ready charges, one final accession
  without charges and one bill-to organization without a billing contact.
- **Depends on:** Invoices; Dashboards by role, starting with client services.
- **Leaves out:** balances, ageing and payments, which stay in the laboratory's accounting system;
  revenue by client or test; forecasts.

### Accounting export of issued invoices

- **Delivers:** a CSV of issued invoices and credit notes for a period, one line per charge, for the
  laboratory's accounting system.
- **Depends on:** Invoices.
- **Port from:** OpenBGA Environmental LIMS `commercial/invoice_csv.py`.
- **Leaves out:** formats of particular accounting packages.

### Invoices in the client portal

- **Delivers:** a portal list of the organization's issued invoices with their PDFs, for portal
  accounts the laboratory marks as billing contacts.
- **Dashboard:** adds New invoices (issued invoices and credit notes that this account has not
  downloaded, by its access records) to the portal home of those accounts, opening the invoice list
  filtered to them.
- **Depends on:** Invoices; Client portal home with work and reports.
- **Leaves out:** paying online.

### Report recipients and the delivery record

- **Delivers:** recipients on an accession besides the submitter (the owner or producer, a third
  party, another practice). Each is an organization or contact with a delivery method (portal, mail,
  fax). Recipients with portal delivery see the accession in their portal and get the notice. A
  delivery record per version and recipient lets staff record mail and fax sent by hand, with who and
  when.
- **Dashboard:** adds Mail and fax not recorded (released versions with a mail or fax
  recipient and no delivery recorded, with the oldest release) to the Client services dashboard,
  opening the list of deliveries filtered to them.
- **Depends on:** Amended reports; Dashboards by role, starting with client services.
- **Leaves out:** sending fax or mail from the application; reports by email
  ([open decision](#open-decisions) 5).

### Machine-readable copy of each report version

- **Delivers:** a JSON copy of each released version, made from the same frozen copy as its PDF, in a
  documented and versioned format (`vl.report-data/1`), and a CSV of its results. Staff and the portal
  can download both.
- **Depends on:** Release preliminary and final reports.
- **Port from:** OpenBGA QM LIMS `reporting/certificate_data.py` (a data copy of the issued
  certificate); OpenBGA Environmental LIMS `reporting/results_csv.py`.
- **Leaves out:** codes from external terminologies (Code maps to external terminologies); an API.

### Catalog and reference data import from CSV

- **Delivers:** species, breeds, specimen types, units, tests with components, panels and reference
  intervals loaded from one CSV per kind, all rows or none, with a preview. Starter files name their
  sources. The same files can be exported, so a laboratory can move its setup between installations.
- **Depends on:** Panels; Reference intervals by species, sex and age.
- **Port from:** OpenBGA Environmental LIMS `dataimport/importing.py` and `dataimport/starter.py`.
- **Leaves out:** shipped content that needs a licence; importing animals or accessions.

### Submission requests from the portal

- **Delivers:** a submission request entered by a portal account, with its animals, specimens and
  tests from the catalog offered for their species, and its history. A printable requisition carries a
  QR code. Client services receives a request, which opens an accession from it with the values
  checked and changed where the specimens differ. A request is a client's statement of intent and
  never records receipt.
- **Dashboard:** adds Requests waiting for receipt (submitted requests not yet received into an
  accession, with the oldest submission) to the Client services dashboard, and Requests not yet
  received (the same, for the requests the account may see) to the portal home. Each opens its list of
  requests filtered to them.
- **Depends on:** Reports in the client portal; Panels; Specimens, condition on receipt and
  rejection; Client portal home with work and reports.
- **Port from:** OpenBGA Environmental LIMS `commercial/submissions.py` (a client-submitted request
  frozen at each submit, accepted into intake).
- **Leaves out:** requests from practice software; payment at submission. This item completes the
  first version.

### Reportable conditions and notification records

- **Delivers:** the laboratory's list of reportable conditions. Each has the authority to notify, a
  category and target time the laboratory enters, the source it cites and a list version. Rules mark
  a reviewed result of a named test and value as matching a condition. A queue shows matches with the
  time elapsed since review. Each match gets a notification record: authority, person, channel, time,
  case class and follow-up.
- **Dashboard:** adds Matches without a notification (matches with no notification record,
  with the part past the condition's target time and the oldest review) as at risk on the Laboratory
  supervisor dashboard and on the dashboard of every role that may record a notification, opening the
  queue of matches filtered to them.
- **Basis:** read the cited text again before building. The National List of Reportable Animal
  Diseases is a proposed rule (APHIS page, last modified 2026-11-16); 9 CFR §147.52(f)(2) (infected
  flocks reported to the Official State Agency within 48 hours); 9 CFR §71.22(f) (reporting by
  timelines set at approval); each State's own list and timing.
- **Depends on:** Independent review of results; Laboratory supervisor dashboard.
- **Leaves out:** a shipped list ([open decision](#open-decisions) 6); sending notices to
  authorities, which stay by the laboratory's channel.

### Official tests and regulatory form fields

- **Delivers:** a test marked official, with the fields its form needs on the accession and animal
  (for example the animal's description and markings, location, accredited veterinarian number, draw
  date). Receipt is refused when required fields are empty. The laboratory sets a draw-to-receipt
  window per test, and the official form number prints on the report.
- **Basis:** read the cited text again before building. 9 CFR §71.22 (approved laboratories and
  official testing); VS Form 10-11 for equine infectious anemia (the form itself, not yet read by the
  project).
- **Depends on:** Order tests on specimens.
- **Leaves out:** filling federal forms or electronic certificate systems; programme minimum counts.

### Staff authorization by section and test

- **Delivers:** authorizations per person for a section or a test, to enter results, to review them,
  or both, with a start date, an optional end and, for official tests, the proficiency certification
  and its expiry. Entry and review are refused without a current authorization. A list shows who is
  authorized for what.
- **Dashboard:** on the Technologist dashboard, the sections a person is authorized for come
  first. It adds Authorizations ending (authorizations and proficiency certifications that end within
  the notice period a supervisor sets, 30 days until changed, with the soonest end) as at risk on the
  Laboratory supervisor dashboard, opening the list of authorizations filtered to them.
- **Basis:** ISO/IEC 17025:2017 §6.2.5 and §6.2.6, as reproduced in the FDA and Vet-LIRN white paper
  (2022); 9 CFR §71.22(e) and (h) (training and proficiency certification for official testing).
- **Depends on:** Independent review of results; Laboratory supervisor dashboard.
- **Leaves out:** training records and competency assessments.

### Specimen storage, retention and disposal

- **Delivers:** storage locations, and a retention class per test, with a longer period for positive
  results where the laboratory sets one. A list shows specimens due for disposal. Disposal is recorded
  with who and when, and the record is kept.
- **Dashboard:** adds Specimens due for disposal (with the oldest day due) to the Technologist
  dashboard, opening that list.
- **Basis:** 9 CFR §54.11(a)(6) and §55.8(d)(6) (records and specimens kept 1 year, positives 5
  years, for approved scrapie and chronic wasting disease laboratories), as examples of periods a
  laboratory enters.
- **Depends on:** Aliquots, blocks, slides and other derived specimens; Bench dashboard for
  technologists.
- **Port from:** OpenBGA Environmental LIMS `receipt/storage.py` and `receipt/storage_models.py`.
- **Leaves out:** shipped periods; disposal of records.

### Legal cases and chain of custody

- **Delivers:** an accession marked as a legal case, with its specimens' custody events (who handed
  over to whom, when, the seal), signed with the password. A custody record is available as a PDF.
- **Depends on:** Specimens, condition on receipt and rejection.
- **Port from:** OpenBGA Environmental LIMS `receipt/models.py` (`CustodyEvent`) and
  `commercial/custody_pdf.py`.
- **Leaves out:** forensic procedures.

### Holds on results and affected reports

- **Delivers:** a hold placed by a supervisor on orders, a run or a test for a period, with a reason
  and an optional reference to a nonconformance kept elsewhere. Held results cannot be reviewed or
  released. A list shows released reports and recipients containing results of a chosen test or run
  between dates.
- **Dashboard:** adds Holds in force (holds whose period includes today, with the number of
  orders they hold) as at risk on the Laboratory supervisor dashboard, opening the list of holds
  filtered to them.
- **Basis:** ISO/IEC 17025:2017 §7.10 (nonconforming work), as reproduced in the FDA and Vet-LIRN
  white paper (2022).
- **Depends on:** Amended reports; Laboratory supervisor dashboard.
- **Leaves out:** nonconformance and corrective action records ([open decision](#open-decisions) 10).

### Method register with approval status

- **Delivers:** a method behind each test with its approval status (in development, approved,
  retired), the date approved and by whom, and its evidence attached. Ordering a test whose method is
  not approved is refused. Retired methods' records are kept.
- **Basis:** ISO/IEC 17025:2017 §7.2.1.5 and §7.2.2 (methods verified or validated before use), as
  reproduced in the FDA and Vet-LIRN white paper (2022). Read the cited text again before building.
- **Depends on:** Test catalog with result components.
- **Port from:** OpenBGA QM LIMS `catalog/evidence.py`.
- **Leaves out:** validation studies and their statistics.

### Earlier results for an animal

- **Delivers:** an animal's accessions and earlier results of the same component, shown at entry,
  review and on the animal's page. The last values can optionally print in the report.
- **Depends on:** Release preliminary and final reports.
- **Leaves out:** charts; results from other laboratories.

### Export outbox and resend

- **Delivers:** an export outbox written in the same transaction as a release or amendment, for each
  export target the administrator sets up. Each entry holds the message kind, target, source version,
  payload checksum, state, attempts, next attempt and last error class. Entries can be resent with a
  reason, and an administrators' page shows what was sent and what failed.
- **Depends on:** Machine-readable copy of each report version; Code maps to external
  terminologies.
- **Port from:** the built outbox (`jobs/models.py` `Notice`) for its states; OpenBGA Environmental
  LIMS `reporting/edd/services.py` for building an export from a frozen copy and mapping tables.
- **Leaves out:** any particular message format, which comes with its own item.

### Delimited file channel from the Interface Engine

- **Delivers:** documentation and a tested example of OpenBGA Interface Engine writing an analyzer's
  results as a delimited file that the result file import reads with a saved mapping.
- **Depends on:** Result file import with saved mappings.
- **Leaves out:** a listener for instrument protocols inside the LIMS.

### Accessibility conformance review

- **Delivers:** automated accessibility checks in the browser journeys of every page, a manual check
  of keyboard use and screen reader labels on the main journeys, and a public statement of what was
  checked and what is known not to work.
- **Basis:** 28 CFR §35.200 (WCAG 2.1 Level AA for web content of state and local governments, from
  April 26, 2027 or April 26, 2028 by population).
- **Depends on:** Submission requests from the portal.
- **Leaves out:** a conformance claim without an outside audit.

### NAHLN results message

- **Delivers:** a NAHLN results message (HL7 v2.6, XML encoding) built from a released version, its
  code maps and its group and premises details, placed in the export outbox and sent over HTTPS with
  the laboratory's certificate. Acknowledgements are recorded.
- **Basis:** NAHLN HL7 Implementation Guide, Results, v5.0 (2020); NAHLN Quick User Guide.
- **Depends on:** Export outbox and resend; Herds, flocks, pens and tanks as subjects; Premises on
  client sites; Reportable conditions and notification records.
- **Leaves out:** orders messaging; animal health regulatory messaging feeds.
- **Skip until:** a NAHLN member laboratory agrees to test it with the project and the project has
  access to the test service and the message profiles ([open decision](#open-decisions) 9).

### HL7 v2 results to a practice system

- **Delivers:** HL7 v2 results messages to one practice software system, built from released
  versions through the export outbox.
- **Depends on:** Export outbox and resend.
- **Leaves out:** orders from practice systems; other practice systems.
- **Skip until:** a named practice software partner and a laboratory that uses it agree to test it
  ([open decision](#open-decisions) 9).

### Reports by email

- **Delivers:** the report PDF sent by email to a recipient who chose email delivery, with the
  recipient's agreement recorded.
- **Depends on:** Report recipients and the delivery record.
- **Leaves out:** fax.
- **Skip until:** the maintainers decide whether reports may travel by email
  ([open decision](#open-decisions) 5).

## Exploring

Not ready to build. Each waits for evidence that laboratories want it.

- Automatic verification of results inside limits the laboratory sets.
- Reflex rules that order a test from a result.
- Summaries across the animals of a herd or flock.
- A complaint log tied to accessions, or a link to the complaints OpenBGA Lab Ops keeps.
- Equipment register, reagent lots and proficiency test events beside results
  ([open decision](#open-decisions) 10).
- Genetics and parentage testing; aquatic system details; wildlife and research submission forms.
- Animal health regulatory messaging and electronic certificate feeds, whose reference sets are
  still being developed.
- Orders from practice software, and a documented API for practice software.
- Coded pathology diagnoses.
- Stewardship tiers on susceptibility reports.

## Not planned

| Left out | Why |
| --- | --- |
| Practice management, appointments and medical records of a clinic | Practice software does this; the LIMS receives what a practice submits |
| In-clinic analyzer software | Other products' work |
| Surveillance and herd databases of animal health authorities | They belong to the authorities; the LIMS exports to them |
| Payments, ledgers, statements and collections | They belong in the laboratory's accounting system; the LIMS exports invoices |
| Document control, training records, internal audits and corrective action | OpenBGA Lab Ops keeps quality records for a laboratory |
| Studies under Good Laboratory Practice and controlled-substance records | Different records with their own rules; not asked for by evidence |
| AI features | Not asked for by evidence, and they add a data processor |
| Several laboratories in one installation | One laboratory per installation |
| Hosting, backups, network controls and physical safeguards | They belong to whoever deploys. See [operations](operations.md) |

## Open decisions

Each changes the order or a design. Until the maintainers decide, the default applies.

| # | Decision | Default applied |
| --- | --- | --- |
| 1 | Accession number format | Two-digit year, a hyphen and a six-digit sequence that starts again each year (`26-000123`), with an optional prefix of up to four letters the administrator sets. Specimens (`26-000123-1`, `26-000123-1.2`) and report versions (`26-000123-R2`) extend it |
| 2 | Whether the product ships reference intervals | No. The laboratory enters its own; the demonstration's are invented and marked |
| 3 | Whether review and release ask for the password again | No: they record the account and time. Pathologist sign-out asks for it, as a sign-off |
| 4 | Who sees an accession in the portal | The submitting organization, narrowed to its sites when its access is; other organizations only when named as portal recipients |
| 5 | Whether reports travel by email | No: email carries a notice with no results and a portal link |
| 6 | Whether the product ships a reportable-disease list | No. The laboratory enters its own with the source it cites |
| 7 | Whether the product ships a breed list | No. Species names ship; breeds are entered or imported by the laboratory |
| 8 | Whether the product ships UCUM codes for its starter units | No. The laboratory fills in the UCUM code column |
| 9 | Whether to pursue NAHLN messaging and practice-system messaging | Later, each waiting for a partner willing to test it |
| 10 | Which OpenBGA product keeps nonconformance, equipment and proficiency records for a veterinary laboratory | OpenBGA Lab Ops keeps nonconformance and corrective action. This product keeps holds and lists of affected reports. Equipment and proficiency are exploring |
| 11 | Whether the portal shows a specimen's receipt decision (rejected, accepted with a deviation) before a report is released | No: the released report lists rejected specimens and deviation statements, and the laboratory tells the client by its own channel |

## Sources

Regulatory texts are United States federal sources unless a row names another. They explain why an
item exists and say nothing about what a particular laboratory must do. Each laboratory identifies
the rules, accreditation and contracts that apply to it.

| Source | Read | Note |
| --- | --- | --- |
| [FDA CVM Vet-LIRN and AAVLD white paper: Comparison of AAVLD Requirements 2021 and ISO/IEC 17025:2017](https://aavld.memberclicks.net/assets/1_Oasis2020/Accreditation/Accreditation_Explained/FDA%20White%20Paper._Accreditation%20of%20VetLIRN%20Laboratories_Comparison%20of%20AAVLD%20Requirements-2021%20and%20ISO%2017025-2017.pdf) (2022-08-15) | 2026-12-08 | Reproduces ISO/IEC 17025:2017 clauses beside the AAVLD Requirements 2021. The licensed ISO text and the current AAVLD document were not read, so clause numbers can differ |
| [AAVLD Requirements for an Accredited Veterinary Medical Diagnostic Laboratory](https://www.aphis.usda.gov/animal_health/nahln/downloads/AAVLD%20Requirements%202018.pdf), AC-1, version 2018-07 | 2026-12-08, read again 2026-12-09 | §5.10.8 to §5.10.10 (interim, final, supplementary and replacement reports); §4.12.2 (inputs to management review, among them changes in the volume and type of work, client feedback and complaints); §5.8.3 and §5.8.4 (departures recorded at receipt, the client consulted when a specimen's suitability is in doubt). A later version exists and was not readable |
| [ASVCP Guidelines: Principles of Quality Assurance and Standards for Veterinary Clinical Pathology, version 3.0](https://repository.up.ac.za/bitstream/handle/2263/76138/Arnold_ASVCP_2019.pdf) (2019), Vet Clin Pathol, doi 10.1111/vcp.12810 | 2026-12-09 | Section 2, Table 2: quality indicators with how often to monitor them (workload, suboptimal samples, turnaround and complaints at least monthly). Section 12, Table 2: post-analytical indicators, among them reports delivered outside the turnaround time and corrected or amended reports. Read in the University of Pretoria repository's copy; guidance, not a requirement |
| [9 CFR §71.22](https://www.law.cornell.edu/cfr/text/9/71.22), approval of laboratories for official testing | 2026-12-08 | Read in Cornell LII's copy because the eCFR did not answer. (c) quality system, (e) training and proficiency, (f) reporting timelines, (h) approval renewal and certified staff |
| [9 CFR §54.11](https://www.law.cornell.edu/cfr/text/9/54.11) (scrapie) and [9 CFR §55.8](https://www.law.cornell.edu/cfr/text/9/55.8) (chronic wasting disease) | 2026-12-08 | Retention for approved laboratories: 1 year for all cases, 5 years for positives. Cornell LII's copy |
| [9 CFR §147.52](https://www.law.cornell.edu/cfr/text/9/147.52), NPIP authorized laboratories | 2026-12-08 | As amended 2025-09-30 (90 FR 46748). (f)(2): infected flocks confirmed by testing reported to the Official State Agency within 48 hours. Cornell LII's copy |
| [APHIS, National List of Reportable Animal Diseases](https://www.aphis.usda.gov/livestock-poultry-disease/surveillance/reportable-diseases) | 2026-12-08 | Page last modified 2026-11-16; its material is supplementary to the proposed rule. A proposal, not in force |
| [NAHLN HL7 Implementation Guide, Results, v5.0](https://vtsl.vetmed.vt.edu/vs/Documents/NAHLN_Results%20IG_v5.pdf) (2020-05-13) | 2026-12-08 | HL7 v2.6 with XML encoding; a patient may be one animal or a group; species coded with SNOMED CT in PID-35 |
| [APHIS, Quick User Guide to NAHLN HL7 Messaging](https://www.aphis.usda.gov/sites/default/files/MessagingQuickGuide.pdf) | 2026-12-08 | Results are sent when "final and verified"; mapping local terms is the most demanding step. No date in the document |
| [APHIS, Official Animal Identification Device Standards, v3.1](https://www.aphis.usda.gov/sites/default/files/animal-id-device-standards.pdf) (2024-11-05) | 2026-12-08, read again 2026-12-09 | Animal identification number (15 digits, country or manufacturer code first); premises identification number (seven characters, the last a check character "based on ISO/IEC 7064:2003", which system not named) and location identifier (six or eight characters, the State or Tribal code first), neither with O or I outside that code (Location Numbering Systems, Table 3). The sample numbers in its table illustrate the format and do not pass a check |
| [9 CFR §81.1](https://www.ecfr.gov/current/title-9/chapter-I/subchapter-B/part-81/section-81.1), definitions (chronic wasting disease) | 2026-12-09 | eCFR current to 2026-12-07: a seven-character premises identification number's check digit "is based upon the ISO 7064 Mod 36/37 check digit algorithm" |
| [APHIS, NAIS Program Standards and Technical Reference, v2.1](https://www.cdfa.ca.gov/ahfss/animal_health/pdfs/nais/program_standard_and_technical_reference10-07.pdf) (October 2007) | 2026-12-09 | Section III gives the ISO 7064 MOD 37,36 check character for premises identification numbers: character values (Table A-2), steps and the worked number 104G7M3 (Table A-4). A copy kept by the California Department of Food and Agriculture; the program has ended, but the algorithm is the one the CFR names |
| [CLSI VET01S, 7th edition](https://clsi.org/shop/standards/vet01s/) (2024-01-09) | 2026-12-08 | Publisher page only. The standard and its tables are licensed |
| [UCUM licence, version 1.1](https://ucum.org/license) (June 2024) | 2026-12-08 | No charge, royalty-free and revocable; distribution with the notices; no changes to the content |
| [Vertebrate Breed Ontology](https://obofoundry.org/ontology/vbo.html) | 2026-12-08 | CC BY 4.0 |
| [NLM, SNOMED CT licensing](https://www.nlm.nih.gov/healthit/snomedct/snomed_licensing.html) | 2026-12-08 | Free in the United States to licensees of the UMLS Metathesaurus under the SNOMED CT Affiliate License; read that licence before distributing any content |
| [UMLS Metathesaurus licence, Appendix 2: SNOMED CT Affiliate License](https://www.nlm.nih.gov/research/umls/knowledge_sources/metathesaurus/release/license_agreement_snomed.html) | 2026-12-08 | 2.1.3 and 8.3: distribution in a licensee's products only under sub-licence, with notices and the release; 2.2.5: messages may carry SNOMED CT identifiers and descriptions. The product ships none; the laboratory enters codes under its own licence |
| [Veterinary Terminology Services](https://vtsl.vetmed.vt.edu/) (NAHLN value sets, veterinary extension of SNOMED CT) | 2026-12-08 | A copyright notice and no licence or terms of use for the value sets. The product ships none |
| [LOINC licence](https://loinc.org/kb/license/) | Not read | The page refused automated reading (HTTP 403) on 2026-12-08. The product ships no LOINC content, so nothing rests on it |
| [28 CFR §35.200](https://www.law.cornell.edu/cfr/text/28/35.200), web and mobile accessibility of state and local governments | 2026-12-08 | WCAG 2.1 Level AA; from April 26, 2027 for public entities of 50,000 people or more and April 26, 2028 for smaller ones and special districts. Cornell LII's copy |
| [45 CFR §160.103](https://www.law.cornell.edu/cfr/text/45/160.103), definitions (HIPAA) | 2026-12-08 | "Individual means the person who is the subject of protected health information." Cornell LII's copy |
| Published submission forms, user guides and fee lists of United States veterinary diagnostic laboratories | 2026-12-08 | Read for the fields a submission carries, receipt and rejection practice, report kinds and fees. Not named here, since this page describes no particular laboratory; the maintainers' research notes list them |
