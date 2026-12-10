# OpenBGA Veterinary LIMS roadmap

This roadmap is the one list of planned work. It lists what is built, what comes Next and Later in
the order the project intends to take it, and what is only being explored. It carries no dates, and
the order can change as laboratories use the software. Reviewed 2026-12-08.

[Product scope](product.md) describes what the application does and plans to do, and
[workflows](workflows.md) how staff and clients use it. This page holds only what is planned.

## What the planned work claims

OpenBGA Veterinary LIMS records what people did and refuses steps taken out of order. It does not
make a laboratory accredited, compliant, certified, approved or validated, and no planned item
should be read, built or described that way. Say what the software records or checks. Where an item
cites a standard or a rule, it says which clause the record supports, never that the laboratory
meets it.

Animal records are not human patient records. Animal owners, producers and submitting
veterinarians are still people: hold only the contact details the work needs, and keep them out of
email notices, logs and audit payloads. Everything in the repository, the demonstration, tests and
screenshots is synthetic.

Reference intervals, breakpoints, reportable-disease lists, retention periods, turnaround targets
and prices are the laboratory's settings. The product ships none of them as a default, and the
demonstration's values are marked as demonstration values. A proposal, or a rule that is not yet in
force, is named as such.

## How work is taken from this list

Each item is one journey a person can complete. It says what it delivers, what it depends on, what
it deliberately leaves out, and which code in a sibling OpenBGA project it can port from. Where a
rule, a standard or a published recommendation is the reason for an item, a Basis line names it, and
[Sources](#sources) gives the texts and the dates they were read. Read the cited text again before
building, because rules change. An item marked "read the cited text again before building" rests
on a text the project read only second-hand or in part.

An item is ready when everything under "Depends on" is built and it carries no "Skip until" line.
Take the first ready item in Next, then in Later, and never an Exploring item. A "Skip until" line
means the whole item waits for something only the maintainers or a real laboratory can supply: a
policy decision, real-world input, a licence, new spending or new access. Skip it and go on to the
next ready one. Where an [open decision](#open-decisions) has a default, build to the default.

An item is done when what it delivers works on the public demonstration with synthetic data, at
desktop and phone widths and in both themes, with the server checking who may do each step, an
audit event for each change, tests, a browser journey, page help, a changelog entry and demonstration
records that show it. Things under "Leaves out" are not part of it. Where a port is named, read the
sibling's code from its Git ref, take the mechanism and rewrite the domain: do not copy another
product's vocabulary or rules. When an item ships, move it to Built in the same change, and update
[product scope](product.md) and [workflows](workflows.md) where they mark it planned.

## Built

| Area | What is in place |
| --- | --- |
| Application shell | Sidebar navigation, a dashboard frame, lists with filters, saved layouts and page sizes, dialogs and forms that work on a phone with a thumb bar and 44 px targets, and light and dark themes |
| Laboratory profile | The laboratory's name, address, contacts, logo, certificates and a retention statement, kept by an administrator |
| Accounts and sign-in | Staff and client portal accounts, closed sign-up, authenticator sign-in with recovery codes and a rule that can require it, password rules, limits on failed sign-ins, session limits with a warning, a list of each person's sessions, sign-in history, compromised-password marking, deactivation with a record of what the account held; optional single sign-on through the laboratory's OpenID Connect provider for staff accounts their owner linked, with no account created or given roles by the provider |
| Roles and capabilities | Staff roles Administrator, Laboratory supervisor, Technologist, Pathologist, Client services and Billing, checked on the server; capabilities as explicit grants to a person or a group, with an optional last day |
| Client organizations | Organizations of a veterinary laboratory's kinds (practices, producers, animal owners, agencies, shelters, zoos, research institutions, referring laboratories), with account numbers, sites (clinics, premises, offices, collection sites), contacts with responsibilities, and a timeline |
| Client portal | Portal accounts that belong to one organization, with access to the whole organization or to listed sites and an optional last day |
| Species and breeds | The laboratory's species, each with a code that never changes once saved, a common and an optional scientific name, a taxonomic group and whether it uses the neutered sex values; each species' breeds with an optional code; the sex values (male, female, castrated male, spayed female, unknown) and age units (days, weeks, months, years); a starter list of seventeen common species loaded by `setup_lab`; retired species and breeds kept on records and not offered for new ones |
| Sections, specimen types and units | The laboratory's sections with an optional lead supervisor, specimen types with their container or tube, the coolant they travel on and whether they can be divided, and units with the symbol printed on reports exactly as written, an optional UCUM code the laboratory fills in and a description; each with a code that never changes once saved, retired instead of deleted and not offered for new records once retired |
| Animals and their identifiers | Animals kept under a client organization, numbered `AN-000123` from a counter that never reuses a number, with a name, species, breed, sex, a date of birth or an estimated age with the day it was given, colour and markings and, for a practice's patient, the owner's name; any number of identifiers stored exactly as written (microchip, official animal identification number checked to be 15 digits, NUES and other ear tags, tattoo, brand, registration number, the client's own); search by name, number or identifier; the client's page lists its animals; a duplicate identifier within an organization asks for confirmation; deactivated, never deleted |
| Test catalog | Orderable tests with a code that never changes, a name, a section, the species each is offered for (every species when none is chosen), the specimen types it accepts, a turnaround target as text and a note for submitters; each test's components, the lines a result reports, numeric with a unit and decimal places, a choice from a list the laboratory keeps, or text, in print order; every saved change kept as a numbered revision that never changes, so orders and results keep what they were made against; tests, components, choice lists and their values retired instead of deleted; read by every staff role and filtered by section, species and specimen type |
| Accessions with their animals | The accession, the laboratory's record of one submission, received by client services or a supervisor and numbered at once (`26-000123`: a two-digit year and a sequence that starts again each year, with an optional prefix of up to four letters an administrator sets) from a counter that never gives a number twice; the submitting organization, site and veterinarian with a licence or accreditation number, the owner or producer (an organization or a name), the bill-to organization, the client's reference, the purpose of testing, the collection date, when, how and by whom it was received, routine or STAT, and the clinical history; its animals chosen from the submitter's or the owner's or recorded on the same page, each with a copy of its species, breed, sex and age at collection; a list with filters and search, an accession page, corrections with a reason, and cancellation with a reason |
| Code maps | Maps from the laboratory's species, breeds, specimen types, tests, test components, units and result choices (and organisms, by code, until they have a list) to a code in an external code system (LOINC, SNOMED CT, UCUM, a NAHLN value set or any system the laboratory names), each with the display text, the release it comes from and the days it is in use; a map points at the record by its code (`DOG/BEAGLE`, `CBC/WBC`, `POS-NEG/POS`), so it can be added before the record exists and stays when the record is retired; at most one map of a record and system in use on any day; maps ended, never deleted, with an end given or moved that is today or later and never removed, and corrections that need a reason and apply to every day the map is in use; import from a CSV file the laboratory prepares, previewed row by row, all rows or none; a list of the records not yet mapped in a system; read by every staff role and kept by supervisors and administrators; no terminology content shipped with the product, and invented demonstration maps marked as such |
| Reference intervals | Reference intervals for numeric components, kept by a supervisor: a species and, optionally, a sex (Male and Female include castrated and spayed animals), an age range from a lower age to under an upper age in days, weeks, months or years, and a breed; low and high limits kept exactly as typed, either open; the component's unit; the source as the laboratory writes it; the first day in use and an optional end. The most specific matching interval applies, in a written order (breed, then age range, then sex); two intervals that would match the same animal equally are refused when saved, also by the database. A preview answers which interval applies to a test's components for a species, sex, age, breed and day. Only the source and the end change, with a reason; intervals are ended, never deleted. The product ships none; the demonstration's are invented and marked as demonstration values |
| Specimens, condition on receipt and rejection | Specimens of an accession's animals, recorded by client services, technologists or a supervisor, each with its type, number of containers and its own collection date where it differs, identified as the accession number and its place (`26-000123-1`), never given again; the coolant as found and container problems on arrival; the receipt decision: accepted, accepted with a deviation (the text, whether the client was consulted and asked for testing to go ahead, and the statement the report prints), rejected with a reason from the laboratory's list (kept by a supervisor) and a note, or not decided yet; corrections with a reason keeping every earlier value; a cancelled accession takes none and keeps its own; the database keeps identifiers and places fixed and refuses deletion; records that support ISO/IEC 17025:2017 §7.4.2 and §7.4.3 |
| Order tests on specimens | Tests from the catalog ordered on an accepted specimen of an open accession by client services, technologists or a supervisor, offered where the test applies to the animal's species and accepts the specimen type, and ordered outside that only with a reason kept for a supervisor; routine or STAT; who asked (the submitter on the form, or the laboratory); each order keeps the test revision it was made against, one open order of a test per specimen; cancellation with a reason by client services or a supervisor before results; a specimen with open orders is not rejected or retyped; each section's worklist of open orders with the accession, animal, specimen, priority and days since receipt in the laboratory's zone, on a phone and a desktop; the accession's status follows its orders from one rule (received while tests are ordered; in progress once one has results, set when results are entered) |
| External identifiers on accessions, animals and specimens | Identifiers that other systems give the laboratory's records (a practice's visit or requisition number, a referral laboratory's accession number, a state record number) on accessions, animals and specimens, each with its system and scheme from the laboratory's list (kept by a supervisor, retired rather than deleted), stored as written, without surrounding spaces, and compared ignoring capitals and spaces; one system gives a value to one record of each kind at a time, held by the database; added, corrected with a reason (the history keeps the earlier value) and ended by the roles that change the record; a cancelled accession takes none; found from the Accessions and Animals lists and a Find by identifier page; nothing is fetched from the other system |
| Premises on client sites | On a client site of kind premises, a premises identification number checked as seven letters and digits with its check character (ISO 7064 MOD 37,36, as the APHIS technical reference works it) and a location identifier of six or eight characters starting with a State or Tribal code, each unique among the organization's active sites; the collection premises chosen on an accession at receipt and through corrections with a reason, a premises site of the submitting or the owner organization, fixed once the accession is cancelled; `accessions.selectors.collection_premises`, what the report prints (the site's name and both numbers), which Release preliminary and final reports prints; the demonstration's invented numbers marked wherever they are shown |
| Specimen labels and scanning | Labels for an accession's specimens as a PDF at the laboratory's label size (2 × 1 inches until a supervisor sets another), one label to a page, each with the specimen identifier as text, as a Code 128 barcode and as a QR code (the identifier only), the animal's name and number and the specimen type, printed and reprinted with a number of copies by the staff who record specimens; every print recorded with who, when, which specimens and how many copies; no label for a rejected specimen or a cancelled accession; a Scan page where a keyboard-wedge scanner, typing or, where the browser can read codes, a phone's camera opens the specimen by its exact identifier |
| Audit and access records | An attributed, append-only change history with request identifiers; access records of what a person opened; sign-offs that keep exactly what was signed with a checksum |
| Platform | Page help on every page, announcements, What's new and the changelog, attachments inspected and given a checksum, scheduled jobs run by one command with an email outbox that retries, and a synthetic demonstration with a reset |
| Release checks | Linting, formatting, unit and browser tests, migration and deployment checks, page-help coverage, static analysis, a dependency audit and a secrets scan on every pull request |

## Why this order

Next builds one complete journey before anything is widened: a client and its animals, an
accession with specimens, tests ordered from a small catalog, results entered against
species-specific reference intervals, independent review, a versioned report, the client reading it
in the portal, an email notice that it is there, and an amendment when a released result was wrong.
Each item adds one step of that journey, so the demonstration shows a working laboratory after the
last of them.

Every person who signs in lands on the dashboard, so the dashboards by role come straight after
result entry rather than after the journey: the frame with the client services dashboard, then the
bench, supervisor and administrator dashboards, each built from what the laboratory already records.
From then on, an item that records a new kind of work adds its figures to the dashboards of the roles
that act on it, so each dashboard grows as the work is built. The client portal home follows the
portal's reports, the laboratory indicators follow amended reports, and the pathologist and billing
dashboards follow the items whose work they count.

Later widens the journey in the order the research found laboratories need it. First the ordering
and specimen work every section shares (panels, add-ons, labels, derived specimens), then the result
kinds of the sections (titres, calculated values, critical results, microbiology, pathology,
necropsy), then bench work (runs, controls, instrument files), then groups of animals and pooled
specimens for livestock and poultry work, referral, billing, delivery to more than the submitter, and
intake from clients. The item "Submission requests from the portal" completes the first version.
Regulatory and programme work follows (reportable conditions, official tests, staff authorization,
retention, custody), then the internal design for interfaces (code maps, external identifiers, an
export outbox), and the interfaces that wait for a partner.

## Next

### Enter results with species reference intervals

- **Delivers:** result entry from a section's worklist or the accession page, by technologists,
  pathologists and supervisors: one line per component, a numeric value kept exactly as typed with
  an optional qualifier (`<`, `>`), a choice from the component's list, or text; "not done" with a
  reason; and a comment on the order. For numeric values the interval for the animal's species, sex
  and age at collection is chosen when the value is saved, kept with the result (its limits, unit and
  which interval it was), and the value flagged low or high against it; a result with no matching
  interval says so. The entrant marks the order complete when every line has a value or "not done".
  A value changed before review needs a reason and keeps the earlier one, shown in the order's
  history.
- **Depends on:** Reference intervals by species, sex and age; Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `analytical/models.py` and `analytical/services.py`
  (results with revisions kept), and `analytical/parsing.py` (values kept as text, read without
  binary floats).
- **Leaves out:** titres, calculated values, organisms and narrative reports; critical limits;
  instrument files; runs and controls.

### Dashboards by role, starting with client services

- **Delivers:** the dashboard becomes one page per role, answering in this order what needs the
  person now, what is at risk and, for the roles that manage it, how the laboratory is doing. It
  shows one role's dashboard at a time. A person whose roles have more than one dashboard chooses
  which under the title, each choice a link with its own address (`?view=supervisor`), and the last
  choice is kept in the person's saved preferences; without one, the page shows the dashboard of the
  first role the person holds of Administrator, Laboratory supervisor, Pathologist, Technologist,
  Client services and Billing. Each figure is declared once, by the app that owns its list, with its
  label, a one-sentence definition shown in Queue definitions, the roles whose dashboard shows it,
  its group, the queryset the linked list builds for the same filters, its parts (a subset with its
  own count and link, such as STAT or received before today) and the date of its oldest record. The
  count is a link to that list with the filters applied, and the list shows the same number at the
  moment of reading; one test checks this for every declared figure on the demonstration seed. A
  figure is counted only for a person who may open its list, through the list's own scope rules; a
  figure of an app that is switched off is absent; a figure whose query fails reads "Could not be
  counted" while the rest of the page shows, each figure in its own savepoint; a group whose figures
  are all zero says "Nothing waiting" or "Nothing at risk"; the dateline gives the time the figures
  were counted. A figure's count, parts and oldest date come from one aggregate query, figures are
  counted on each request and not cached, and a test holds each role's page to a fixed number of
  queries whatever the number of records. Status is given as text and an icon, never by colour
  alone. A Specimens list under Accessioning, read by every staff role, with the specimen
  identifier (the link), accession, animal number and name, specimen type, received, decision,
  decided and rejection reason; filters for the decision (with "may take tests" for accepted and
  accepted with a deviation), whether the accession is cancelled, received and decided dates, client
  consulted and rejection reason; and search by specimen identifier, accession number or animal. The
  Accessions list gains a filter for accessions with no specimen. The Client services dashboard
  shows, as needing the person now: Specimens not decided yet (specimens whose receipt decision is
  "not decided yet" on accessions that are not cancelled, with the part received before the
  laboratory's today and the oldest time of receipt); Accessions with no specimen (accessions with
  status Received and no specimen recorded, with the oldest time of receipt); and the built Active
  organizations without an active contact. As at risk: Deviations without client consultation
  (specimens accepted with a deviation, on accessions that are not cancelled, where the client is not
  recorded as consulted). And Received today: accessions received on the laboratory's today that are
  not cancelled, with the STAT part. Recently added organizations stays on the client services
  dashboard only. Until a role's own dashboard item is built, its dashboard shows the announcements
  and Recently added organizations, and a panel another item has put on the dashboard stays on every
  staff role's page until a role's item moves it. Page help, the interface standards (groups and
  parts) and the demonstration seed are updated so that each figure shows a count.
- **Basis:** AAVLD Requirements, version 2018-07, §5.8.3 and §5.8.4 (departures from specified
  conditions recorded at receipt; the client consulted before proceeding and the discussion
  recorded); ISO/IEC 17025:2017 §7.4.3, as reproduced in the FDA and Vet-LIRN white paper (2022).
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
  dashboard is built. It answers what to pick up next and where work is piling up. As needing the
  person now: one row per active section with open orders (orders ordered or in progress on
  accessions that are not cancelled, the orders its worklist shows), each with its STAT part and its
  oldest order as days since receipt, counted as the worklist counts them; the count opens the
  section's worklist and the STAT part the worklist filtered to STAT; rows with STAT orders first,
  then by the oldest; sections with no open orders folded into one line that opens Worklists. Then
  Specimens not decided yet, as the client services dashboard defines it. No performance figures.
  When Turnaround targets and overdue work is built, each section row also carries its overdue and
  due-today parts, opening the orders that item lists, in place of the panel that item puts on the
  dashboard; whichever of the two items is built second makes the move. The demonstration seed gives
  open orders to at least two sections, one of them STAT.
- **Depends on:** Dashboards by role, starting with client services.
- **Leaves out:** assigning technologists to sections (Staff authorization by section and test
  orders the rows by a person's authorizations); counts per person.

### Laboratory supervisor dashboard

- **Delivers:** the Laboratory supervisor dashboard. It answers where work is piling up in the
  sections the person leads, what is stuck at receipt and how receipt is going. As needing the person
  now: one row per section whose lead supervisor is the person, as on the bench dashboard, with one
  more part, ordered outside the catalog's rule, opening the worklist filtered to those orders; a
  person who leads no section sees every section and the page says so. As at risk: Specimens not
  decided since before today (the received-before-today part of Specimens not decided yet); and
  Deviations without client consultation, as the client services dashboard defines it. As how the
  laboratory is doing: Receipt outcomes for the current month to date beside the previous whole
  month, each the laboratory's calendar month in its time zone: specimens decided (the workload),
  and rejected and accepted with a deviation, each as a count and as a share of specimens decided to
  one decimal place, with the five rejection reasons most used in the month and their counts. A
  specimen counts in the month of its current decision, so a decision corrected later counts once,
  in the month of the correction; specimens of cancelled accessions count; a month with no decided
  specimens shows no share. Under it, the last twelve whole months as a table, with the rejected
  share drawn as a line from the same table. Every count opens the Specimens list filtered to that
  decision, those dates and, for a reason, that reason. Counted on request from the stored decision
  times, which are indexed. When Turnaround targets and overdue work is built, the section rows carry
  the overdue and due-today parts as on the bench dashboard. The demonstration seed has decided
  specimens in this month and the last, at least one rejected and one deviation without consultation.
- **Basis:** ASVCP Guidelines: Principles of Quality Assurance and Standards for Veterinary
  Clinical Pathology, version 3.0 (2019), Section 2, Table 2 (workload and suboptimal samples
  counted at least monthly); AAVLD Requirements, version 2018-07, §4.12.2 g (changes in the volume
  and type of work as an input to management review); ISO/IEC 17025:2017 §8.9.2 h, as reproduced in
  the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Bench dashboard for technologists.
- **Leaves out:** targets for the shares, which are the laboratory's; receipt outcomes by section,
  since specimens are decided before a section takes them; complaints and client feedback (a
  complaint log is being explored).

### Administrator dashboard

- **Delivers:** the Administrator dashboard. It answers whether the scheduled jobs and email the
  laboratory relies on are running. As needing the person now: Scheduled jobs that failed (jobs
  whose last run failed, with the oldest last success) and Email notices that failed (notices with
  status Failed, with the part waiting to be retried), both opening the Scheduled jobs page, whose
  own counts are the same; and Announcements showing now, opening the Announcements list filtered to
  Showing. As at risk: the scheduler's state as the Scheduled jobs page works it out (running, not
  started since a given time, or never run), in words with its time. No performance figures. An
  administrator chooses the other roles' dashboards as any person with several roles does. The
  demonstration seed has one failed notice.
- **Depends on:** Dashboards by role, starting with client services.
- **Leaves out:** account figures, which stay in Accounts & roles with its own filters; server
  health, which belongs to whoever deploys.

### Independent review of results

- **Delivers:** a review queue of complete orders for holders of the capability Can review and
  release results. The reviewer sees the values, flags, intervals, comments and history, and accepts
  the order or returns it to the entrant with a reason. Someone who entered or changed any value of an
  order cannot review it, and the server refuses it. A reviewed order is locked: its values change
  only through an amendment. Each review records who and when. It adds to the dashboards: Waiting
  for your review (complete orders whose values the person neither entered nor changed, with the
  STAT part and the oldest time marked complete), opening the review queue, as needing the person now
  on the dashboard of each holder of the capability, whatever the role; and Returned to you (orders
  returned to the person who entered them and not yet complete again, with the oldest return) on the
  Technologist dashboard.
- **Basis:** ISO/IEC 17025:2017 §6.2.6 (personnel authorized for reviewing and authorizing results),
  as reproduced in the FDA and Vet-LIRN white paper (2022); NAHLN Quick User Guide (results are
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
  `26-000123-R2`) by a holder of Can review and release results. A version is preliminary while
  some ordered tests are not yet reviewed, and lists them as pending; it is final when every order is
  reviewed or cancelled and every specimen accepted or rejected, and names the preliminary versions it
  replaces. A version is a frozen copy of what it reports and a PDF made from that copy, with its
  SHA-256 checksum; it never changes. The PDF carries the laboratory's name and address, the report
  number and page numbers on every page, the submitter, owner, animals with species, breed, sex and
  age, specimens with collection and receipt dates, rejected specimens and deviation statements,
  each test with its values, units, intervals and flags, comments, who reviewed and released, the
  version and what it replaces, the collection premises with its premises identification number
  and location identifier as `accessions.selectors.collection_premises` gives them, and a clear
  end of report. Staff read and download every version from
  the accession. It adds Reviewed, not yet released (accessions with a reviewed order that no
  released version reports, with the oldest review, opening the Accessions list with a filter for
  them) to the dashboards that show Waiting for your review, and from then on Deviations without
  client consultation counts only accessions with no final version.
- **Basis:** AAVLD Requirements, version 2018-07, §5.10.8 (interim reports uniquely identified,
  listing tests completed and pending; the final report references the interim reports it replaces);
  ISO/IEC 17025:2017 §7.8.2.1 (report content) and AAVLD Requirements 2021 §5.10.2.3 (unique
  identification on each page and a clear end of report), as reproduced in the FDA and Vet-LIRN
  white paper (2022).
- **Depends on:** Independent review of results.
- **Port from:** OpenBGA Environmental LIMS `reporting/models.py` (`Report`, `ReportVersion`,
  `ReportFile`) and `reporting/pdf.py` (a PDF from a frozen copy that fetches nothing from outside);
  OpenBGA QM LIMS `reporting/models.py` (immutable versions with a checksum).
- **Leaves out:** amendments (Amended reports); report recipients other than the submitter; a
  machine-readable copy; images; narrative pathology sections; signatures with the password.

### Reports in the client portal

- **Delivers:** in the client portal, a list of the accessions the portal account may see (its
  organization's accessions as submitter, narrowed to its sites when its access is narrowed), with
  number, client reference, animals, date received and status, and each accession's released report
  versions to read and download, the current one marked and replaced ones marked as replaced. Nothing
  unreleased is shown. Each download is an access record. Another organization's accession answers
  as not found. Phone first: the list reads as stacked rows and the report opens in one tap.
- **Depends on:** Release preliminary and final reports.
- **Port from:** OpenBGA Environmental LIMS `reporting/portal_views.py` (every query starts from the
  signed-in client).
- **Leaves out:** recipients other than the submitter; invoices; submitting requests; results shown
  as data on the page rather than in the report.

### Client portal home with work and reports

- **Delivers:** the portal home answers what is new from the laboratory and what is still there,
  above the organization's details, sites and contacts. New reports: accessions with a report
  version released in the last 30 days that this portal account has not downloaded, by its access
  records. At the laboratory: accessions that are not cancelled and have no final version, with the
  part that has a preliminary version and the oldest date received. Each count opens the portal's
  accession list with a filter the list gains for it. Both count only the accessions the account may
  see under the portal's rules ([open decision](#open-decisions) 4), narrowed to its sites when its
  access is; an account with no access in force sees neither count and reads that the laboratory has
  not given it access to any work. Zero reads "No new reports" or "Nothing at the laboratory". No
  animal name, owner name or result is shown on the home page. Phone first: each count is one row
  and one tap. The counts come from two aggregate queries, held by a query-count test. Each of the
  demonstration's two portal accounts shows both counts.
- **Depends on:** Reports in the client portal.
- **Port from:** the built portal scope (`clients/portal.py` `current_access` and `portal_sites`).
- **Leaves out:** specimens the laboratory rejected, until the maintainers decide whether the portal
  shows receipt decisions before a report is released ([open decision](#open-decisions) 11);
  invoices (Invoices in the client portal adds them); requests (Submission requests from the portal
  adds them); turnaround figures for the client.

### Report-ready email notices

- **Delivers:** when a version is released, an email notice through the outbox to each portal
  account of the submitting organization that may see the accession and has not turned the notice
  off, and to contacts with the Results and reports responsibility who have an email address. The
  notice names the laboratory, the accession number and the client's reference, and links to the
  portal. It carries no result, animal name or owner name. The demonstration keeps email off and
  shows the notices as not sent.
- **Depends on:** Reports in the client portal.
- **Port from:** the built outbox (`jobs/outbox.py`, `jobs/registry.py` `NOTICE_TOPICS`).
- **Leaves out:** the report attached to the email ([open decision](#open-decisions) 5); text
  messages; fax.

### Amended reports

- **Delivers:** an amendment of a released accession, opened by a supervisor with a reason: the
  results it names are reopened for correction, each correction keeping the original value; details
  of the accession and its animals can be corrected with a reason too; corrected orders are reviewed
  again by someone who did not correct them; and the next version is released as an amended report,
  headed "Amendment to report" with the number it replaces and the reason. The replaced version stays
  readable by staff and in the portal, marked as replaced. The report-ready notice says a report was
  amended.
- **Basis:** ISO/IEC 17025:2017 §7.5.2 (original and amended data kept, with the date, what changed
  and who) and §7.8.8.2 (amendments to an issued report only as a further document identified as an
  amendment), as reproduced in the FDA and Vet-LIRN white paper (2022); AAVLD Requirements, version
  2018-07, §5.10.9 (a supplement references the original report).
- **Depends on:** Report-ready email notices.
- **Leaves out:** telling recipients other than the submitter; lists of reports affected by a
  problem (Holds on results and affected reports).

### Monthly laboratory indicators

- **Delivers:** a Laboratory indicators page for Laboratory supervisors and Administrators, opened
  from the supervisor dashboard, that gathers the figures a laboratory brings to management review.
  Each indicator is a table with a column for each of the last twelve whole months and one for the
  current month to date, months being the laboratory's calendar months in its time zone, with a line
  drawn from the table. Workload: accessions received, specimens decided and orders reviewed, by
  section where an order has one. Receipt outcomes, as the supervisor dashboard defines them; the
  dashboard then shows only the current month's rejected and deviation shares, each a link to this
  page. Turnaround: orders finished by their due day as a share of finished orders with a known
  completion and a target, by section and by month of receipt, as Turnaround targets and overdue
  work counts them. Amended reports: amended versions as a share of the report versions released in
  the month, by month of release. Cancelled orders, orders of cancelled accessions and cancelled
  accessions are left out of workload and turnaround. The page help defines each numerator,
  denominator and clock. A whole month's figures are stored when the scheduled jobs close the month,
  using the calendar and targets in force then, so a later change to a target does not rewrite it; a
  supervisor can count a closed month again with a reason, and the earlier figures are kept. The
  current month is counted on request. Every number opens the records behind it. The demonstration
  seed gives each indicator at least two months.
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

- **Delivers:** panels kept by a supervisor: a code, a name, the tests it orders, the species it is
  offered for; ordering a panel on a specimen orders each of its tests at once, and the order shows
  which panel they came from. A test of a panel can be cancelled on its own with a reason.
- **Depends on:** Order tests on specimens.
- **Leaves out:** reflex rules that order a test from a result; panel prices (Price lists and charges
  on accessions).

### Add-on tests after receipt

- **Delivers:** a test added to an accepted specimen after receipt, recording who asked, how
  (telephone, email, portal message) and when, and the staff member who checked that enough
  specimen is left. An add-on on an accession whose final report is released reopens it; the next
  version is a final report that names the version it replaces.
- **Basis:** AAVLD Requirements, version 2018-07, §5.10.10 (a new report references the one it
  replaces).
- **Depends on:** Order tests on specimens; Amended reports.
- **Leaves out:** requests for add-ons from the portal; charging for them.

### Aliquots, blocks, slides and other derived specimens

- **Delivers:** specimens made from a specimen (an aliquot, a tissue cassette or block, a slide, a
  culture isolate, a nucleic acid extract), each with an identifier that extends its parent's
  (`26-000123-1.2`), its kind and the date made; tests ordered on a derived specimen; and the lineage
  shown on each specimen and printed where the report lists specimens.
- **Basis:** ISO/IEC 17025:2017 §7.4.2 (identification kept when items are subdivided), as
  reproduced in the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Specimens, condition on receipt and rejection.
- **Leaves out:** storage locations; how much of a specimen is left.

### Titre results

- **Delivers:** a titre result kind for serology: the dilution series the component uses, the
  endpoint entered as a dilution (`1:640`) and kept as its reciprocal, results above or below the
  series, and an interpretation (positive, negative, suspect) from cutoffs the laboratory sets by
  species. Titres print as dilutions.
- **Depends on:** Enter results with species reference intervals.
- **Leaves out:** paired-serum comparison; serovar panels beyond one component per serovar.

### Calculated results

- **Delivers:** a calculated component worked from other components of the same order by a formula a
  supervisor writes from a fixed set of operations (sum, difference, product, ratio), with the
  rounding it uses; recalculated when an input changes; and the formula with its inputs shown at
  entry, review and in the order's history.
- **Basis:** ISO/IEC 17025:2017 §7.11.6 (calculations and data transfers checked), as reproduced in
  the FDA and Vet-LIRN white paper (2022).
- **Depends on:** Enter results with species reference intervals.
- **Port from:** OpenBGA Environmental LIMS `analytical/calculations.py` and `analytical/worksheets.py`
  (a calculation worked again from its stored inputs).
- **Leaves out:** formulas across orders or accessions; free-form expressions.

### Critical results and the call log

- **Delivers:** critical limits on reference intervals; a result past one marked critical at entry
  and listed until a call is recorded; and a call log on the accession for any result given by
  telephone or in person: to whom, by whom, when, what was given and whether it was read back. It
  adds Critical results without a call (results marked critical with no call recorded, with the
  oldest time marked) as at risk on the Technologist and Laboratory supervisor dashboards, opening
  the list of critical results.
- **Depends on:** Enter results with species reference intervals; Laboratory supervisor dashboard.
- **Leaves out:** paging or text alerts; deadlines for calls, which are the laboratory's procedure.

### Cultures and isolates

- **Delivers:** a culture result kind: growth or no growth, and for growth the isolates, each a
  derived specimen numbered from the culture, with an amount of growth (the laboratory's scale) and
  an identification from the laboratory's organism list, entered once the identification is done and
  replaced later only with a reason. A preliminary report can show growth before identification.
  The laboratory keeps its organism list with codes of its own.
- **Depends on:** Enter results with species reference intervals; Aliquots, blocks, slides and other
  derived specimens.
- **Port from:** OpenBGA QM LIMS `analytical/isolates.py` (isolates and identifications, a later
  identification replacing the current one with a reason; the idea, not its manufacturing rules).
- **Leaves out:** susceptibility (next item); instrument identification files; a shipped organism
  list.

### Antimicrobial susceptibility

- **Delivers:** a susceptibility order on an isolate with the laboratory's panel of drugs; each drug's
  measured value (MIC or zone diameter) and an interpretation (susceptible, intermediate,
  susceptible-dose dependent, resistant, or no interpretation) worked from a breakpoint table the
  laboratory enters by species, organism group, drug and body site, with the document and edition it
  comes from; the breakpoint used kept with each result; and a report table per isolate.
- **Basis:** CLSI VET01S, 7th edition (2024), is the laboratory's reference where it uses CLSI
  veterinary breakpoints. Its tables are licensed and are not shipped.
- **Depends on:** Cultures and isolates.
- **Leaves out:** shipped breakpoints; stewardship tiers or drug suppression rules; instrument files.

### Narrative pathology reports and pathologist sign-out

- **Delivers:** a narrative result kind for cytology, histopathology and similar work: gross
  description, microscopic description, diagnoses (one per line), comment, and a choice between a
  full report and a diagnosis only, with text snippets a pathologist keeps; sign-out by a
  pathologist with a sign-off (meaning Approved, the password entered again) that serves as the
  review; and the section printed in the report with the pathologist's name.
- **Depends on:** Release preliminary and final reports; Aliquots, blocks, slides and other derived
  specimens.
- **Port from:** the built sign-offs (`core/signoffs.py`).
- **Leaves out:** coded diagnoses; images (next item); body diagrams; dictation.

### Images on results and reports

- **Delivers:** images attached to an order (inspected and given a checksum, never changed), with a
  caption, and the ones chosen printed in the report; other files attached for staff only.
- **Depends on:** Narrative pathology reports and pathologist sign-out.
- **Port from:** the built attachments (`attachments/services.py`, `attachments/inspection.py`).
- **Leaves out:** whole-slide images and viewers; image editing.

### Necropsy cases

- **Delivers:** a necropsy order on a body: gross findings recorded by the prosector, a preliminary
  report of gross findings, tissues taken as derived specimens and sent to other sections as orders
  on the same accession, and the body's disposition (cremation, disposal, return) recorded with the
  date. The final report gathers the sections' results with the pathologist's summary.
- **Depends on:** Narrative pathology reports and pathologist sign-out.
- **Leaves out:** weight-based disposal fees; forensic procedures (Legal cases and chain of custody).

### Pathologist dashboard

- **Delivers:** the Pathologist dashboard, replacing the bench dashboard a pathologist sees until
  then. It answers which case to sign out next, which cases nobody has taken and which cases wait on
  other sections. Narrative and necropsy orders gain an assigned pathologist, set by a supervisor or
  by a pathologist taking the case, recorded with who and when. As needing the person now: Your
  cases (open narrative and necropsy orders assigned to the person, not signed out, with the STAT
  part and the oldest receipt); Cases nobody has taken (open narrative and necropsy orders with no
  assigned pathologist); and Waiting for your review where the person holds the capability. As at
  risk: Your cases waiting on other sections (the person's cases whose accession has open orders in
  another section, with the part where only one such order is open); and Necropsies without a
  preliminary report (necropsy orders with gross findings recorded and no released version on the
  accession after the hours the laboratory sets; the row is absent until a supervisor sets them).
  When Turnaround targets and overdue work is built, Your cases carries the overdue and due-today
  parts. Each count opens the Accessions list or a worklist with a filter it gains for it. No
  performance figures; turnaround by pathologist is left out. The demonstration seed has an assigned
  case, an unassigned one and a necropsy waiting on another section.
- **Depends on:** Necropsy cases; Bench dashboard for technologists.
- **Leaves out:** counts or turnaround per pathologist; case distribution rules; workload units.

### Runs and plate layouts

- **Delivers:** a run that gathers open orders of one test for a set-up day, with the instrument used
  as text, the operator, and for plate tests a layout of wells holding orders and controls; a run sheet
  as CSV and PDF for setting up the instrument; and results entered from the run.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `analytical/run_lists.py` and `analytical/run_sequences.py`;
  OpenBGA QM LIMS `analytical/plates.py` for the plate idea.
- **Leaves out:** controls and acceptance (next item); an equipment register; scheduling of set-up
  days.

### Run controls and acceptance

- **Delivers:** controls on a run with the ranges the laboratory sets for each control material; the
  run accepted or rejected by someone other than its operator, with a reason when rejected; results
  from a rejected run cannot be reviewed and are entered again on a new run. It adds Runs waiting
  for acceptance (runs with results whose operator is not the person, with the oldest) to the
  Technologist dashboard, opening the list of runs filtered to them.
- **Depends on:** Runs and plate layouts; Independent review of results.
- **Port from:** OpenBGA Environmental LIMS `analytical/qc.py` (the evaluation pattern only).
- **Leaves out:** multi-rule control statistics and charts; reagent lots.

### Result file import with saved mappings

- **Delivers:** results read from an instrument or plate-reader file (CSV, tab-separated or XLSX):
  a mapping saved per test (separator, decimal mark, header row, which column holds the specimen or
  well and which the value, long or wide layout), a preview of what each row will set and why a row
  is refused, then commit; the original file stored with its checksum; and each result showing the
  file and row it came from.
- **Depends on:** Runs and plate layouts; Enter results with species reference intervals.
- **Port from:** OpenBGA Environmental LIMS `analytical/import_profiles.py`,
  `analytical/importing.py` and `analytical/workbook_import.py`; OpenBGA QM LIMS
  `core/file_imports.py` and `analytical/rawdata.py`.
- **Leaves out:** instrument protocols (Delimited file channel from the Interface Engine); vendor
  presets.

### Herds, flocks, pens and tanks as subjects

- **Delivers:** a group record under a client organization at a premises (kind herd, flock, pen,
  tank, lot or other, species, production class), chosen on an accession as its subject, with the
  number in the group, affected and dead recorded on the accession; specimens and results for the
  group; the report printing group results.
- **Basis:** NAHLN HL7 Implementation Guide v5.0 ("patient" may be a single animal or a group such
  as a herd or flock).
- **Depends on:** Premises on client sites.
- **Leaves out:** group-level summaries across many animals; mixed species in one group.

### Many animals on one accession

- **Delivers:** many animals added to an accession at once from rows pasted or uploaded as CSV
  (identifier or tube number, and optionally name, sex, age), all of one species, with one specimen
  each and the same tests ordered for all; a preview with refused rows named, then commit; results
  entered down a column; and the report printing one row per animal.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `dataimport/importing.py` (a preview run inside a
  rolled-back transaction, then all rows or none).
- **Leaves out:** animals of several species in one upload.

### Pooled specimens

- **Delivers:** a pooled specimen made from specimens of several animals of one accession, up to the
  pool size the test allows; a result on the pool; and the report listing each pool with its members.
- **Depends on:** Many animals on one accession; Aliquots, blocks, slides and other derived
  specimens.
- **Leaves out:** automatic retesting of a positive pool's members, which staff order.

### Referral to another laboratory

- **Delivers:** a register of referral laboratories; an order marked as referred with the laboratory,
  shipping date and tracking number; a send-out list; the referral laboratory's accession number and
  report attached when it comes back; its results entered against the order and printed with the
  name of the laboratory that performed them. It adds to the Client services dashboard Referred,
  not shipped (referred orders with no shipping date, with the oldest) as needing the person now,
  and Referrals without results (shipped referred orders with no results after the days the
  laboratory sets for the referral laboratory, absent until one is set) as at risk, both opening
  the send-out list filtered to them.
- **Depends on:** Order tests on specimens; Release preliminary and final reports; Dashboards by
  role, starting with client services.
- **Port from:** OpenBGA Environmental LIMS `receipt/subcontracts.py` and
  `receipt/subcontract_models.py`.
- **Leaves out:** electronic exchange with the referral laboratory; referral fees.

### Price lists and charges on accessions

- **Delivers:** price lists with an effective date kept by billing; prices for tests and panels, an
  accession fee, a STAT surcharge and other fees the laboratory names; charge lines written on the
  accession as tests are ordered, at the price then in effect, to the bill-to organization; manual
  charges and credits with a reason; and charges that become ready to invoice when the final report
  is released.
- **Depends on:** Panels; Referral to another laboratory.
- **Port from:** OpenBGA Environmental LIMS `commercial/pricing.py`.
- **Leaves out:** taxes; payments; programme-funded testing rules.

### Invoices

- **Delivers:** invoices per bill-to organization for a period billing chooses, gathering ready
  charges, issued as a frozen copy with a number (`INV-000123`) and a PDF; credit notes against an
  issued invoice; nothing issued is changed.
- **Depends on:** Price lists and charges on accessions.
- **Port from:** OpenBGA Environmental LIMS `commercial/invoices.py` and `commercial/invoice_pdf.py`.
- **Leaves out:** payments, balances and statements, late fees and credit holds, which stay in the
  laboratory's accounting system.

### Billing dashboard

- **Delivers:** the Billing dashboard, replacing the announcements and organizations a billing
  account sees until then. It answers what is ready to invoice, what was missed and what will stop
  an invoice. As needing the person now: Ready to invoice (charge lines that are ready and on no
  issued invoice, with the number of bill-to organizations, the total amount and the oldest day
  ready); and Final with no charges (accessions with a final version and no charge line other than
  credits, with the oldest release). As at risk: Ready charges without a billing contact (ready
  charges whose bill-to organization is inactive or has no active contact with the Billing
  responsibility). As how billing is doing: invoices and credit notes issued in the current month to
  date and in the previous whole month, as counts and amounts. Amounts are exact decimals in the
  laboratory's currency. Each count opens the list of charges, the Accessions list or the Client
  organizations list with a filter it gains for it. The demonstration seed has ready charges, one
  final accession without charges and one bill-to organization without a billing contact.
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
  accounts the laboratory marks as billing contacts. It adds New invoices (issued invoices and credit
  notes that this account has not downloaded, by its access records) to the portal home of those
  accounts, opening the invoice list filtered to them.
- **Depends on:** Invoices; Client portal home with work and reports.
- **Leaves out:** paying online.

### Report recipients and the delivery record

- **Delivers:** recipients on an accession besides the submitter (the owner or producer, a third
  party, another practice), each an organization or contact with a delivery method (portal, mail,
  fax); recipients with portal delivery see the accession in their portal and get the notice; and a
  delivery record per version and recipient, where staff record mail and fax sent by hand with who
  and when. It adds Mail and fax not recorded (released versions with a mail or fax recipient and
  no delivery recorded, with the oldest release) to the Client services dashboard, opening the list
  of deliveries filtered to them.
- **Depends on:** Amended reports; Dashboards by role, starting with client services.
- **Leaves out:** sending fax or mail from the application; reports by email
  ([open decision](#open-decisions) 5).

### Turnaround targets and overdue work

- **Delivers:** the laboratory's working days and holidays; a due date for each order worked from
  the test's target in business days from receipt; overdue and due-today lists per section and on the
  dashboard; and turnaround counts by test and month.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `receipt/scheduling.py`.
- **Leaves out:** notices to clients about delays.

### Machine-readable copy of each report version

- **Delivers:** a JSON copy of each released version, made from the same frozen copy as its PDF, in a
  documented and versioned format (`vl.report-data/1`), and a CSV of its results, both downloadable by
  staff and in the portal.
- **Depends on:** Release preliminary and final reports.
- **Port from:** OpenBGA QM LIMS `reporting/certificate_data.py` (a data copy of the issued
  certificate); OpenBGA Environmental LIMS `reporting/results_csv.py`.
- **Leaves out:** codes from external terminologies (Code maps to external terminologies); an API.

### Catalog and reference data import from CSV

- **Delivers:** species, breeds, specimen types, units, tests with components, panels and reference
  intervals loaded from one CSV per kind, all rows or none, with a preview; starter files that name
  their sources; and the same files exported, so a laboratory can move its setup between
  installations.
- **Depends on:** Panels; Reference intervals by species, sex and age.
- **Port from:** OpenBGA Environmental LIMS `dataimport/importing.py` and `dataimport/starter.py`.
- **Leaves out:** shipped content that needs a licence; importing animals or accessions.

### Submission requests from the portal

- **Delivers:** a submission request entered by a portal account: its animals, specimens and tests
  from the catalog offered for their species, and the history; a printable requisition with a QR
  code; and receipt of a request by client services, which opens an accession from it with the
  values checked and changed where the specimens differ. A request is a client's statement of intent
  and never records receipt. It adds Requests waiting for receipt (submitted requests not yet
  received into an accession, with the oldest submission) to the Client services dashboard, and
  Requests not yet received (the same, for the requests the account may see) to the portal home,
  each opening its list of requests filtered to them.
- **Depends on:** Reports in the client portal; Panels; Specimens, condition on receipt and
  rejection; Client portal home with work and reports.
- **Port from:** OpenBGA Environmental LIMS `commercial/submissions.py` (a client-submitted request
  frozen at each submit, accepted into intake).
- **Leaves out:** requests from practice software; payment at submission. This item completes the
  first version.

### Reportable conditions and notification records

- **Delivers:** the laboratory's list of reportable conditions, each with the authority to notify, a
  category and target time the laboratory enters, the source it cites and a list version; rules that
  mark a reviewed result of a named test and value as matching a condition; a queue of matches with
  the time elapsed since review; and a notification record per match: authority, person, channel,
  time, case class and follow-up. It adds Matches without a notification (matches with no
  notification record, with the part past the condition's target time and the oldest review) as at
  risk on the Laboratory supervisor dashboard and on the dashboard of every role that may record a
  notification, opening the queue of matches filtered to them.
- **Basis:** read the cited text again before building. The National List of Reportable Animal
  Diseases is a proposed rule (APHIS page, last modified 2026-11-16); 9 CFR §147.52(f)(2) (infected
  flocks reported to the Official State Agency within 48 hours); 9 CFR §71.22(f) (reporting by
  timelines set at approval); each State's own list and timing.
- **Depends on:** Independent review of results; Laboratory supervisor dashboard.
- **Leaves out:** a shipped list ([open decision](#open-decisions) 6); sending notices to
  authorities, which stay by the laboratory's channel.

### Official tests and regulatory form fields

- **Delivers:** a test marked official, with the fields its form needs on the accession and animal
  (for example the animal's description and markings, location, accredited veterinarian number,
  draw date), refused for receipt when required fields are empty, and a draw-to-receipt window the
  laboratory sets per test; the official form number printed on the report.
- **Basis:** read the cited text again before building. 9 CFR §71.22 (approved laboratories and
  official testing); VS Form 10-11 for equine infectious anemia (the form itself, not yet read by the
  project).
- **Depends on:** Order tests on specimens.
- **Leaves out:** filling federal forms or electronic certificate systems; programme minimum counts.

### Staff authorization by section and test

- **Delivers:** authorizations per person for a section or a test, to enter results, to review them,
  or both, with a start date, an optional end and, for official tests, the proficiency certification
  and its expiry; entry and review refused without a current authorization; and a list of who is
  authorized for what. On the Technologist dashboard, the sections a person is authorized for come
  first; and it adds Authorizations ending (authorizations and proficiency certifications that end
  within the notice period a supervisor sets, 30 days until changed, with the soonest end) as at risk
  on the Laboratory supervisor dashboard, opening the list of authorizations filtered to them.
- **Basis:** ISO/IEC 17025:2017 §6.2.5 and §6.2.6, as reproduced in the FDA and Vet-LIRN white paper
  (2022); 9 CFR §71.22(e) and (h) (training and proficiency certification for official testing).
- **Depends on:** Independent review of results; Laboratory supervisor dashboard.
- **Leaves out:** training records and competency assessments.

### Specimen storage, retention and disposal

- **Delivers:** storage locations; a retention class per test, with a longer period for positive
  results where the laboratory sets one; a list of specimens due for disposal; and disposal recorded
  with who and when, the record kept. It adds Specimens due for disposal (with the oldest day due)
  to the Technologist dashboard, opening that list.
- **Basis:** 9 CFR §54.11(a)(6) and §55.8(d)(6) (records and specimens kept 1 year, positives 5
  years, for approved scrapie and chronic wasting disease laboratories), as examples of periods a
  laboratory enters.
- **Depends on:** Aliquots, blocks, slides and other derived specimens; Bench dashboard for
  technologists.
- **Port from:** OpenBGA Environmental LIMS `receipt/storage.py` and `receipt/storage_models.py`.
- **Leaves out:** shipped periods; disposal of records.

### Legal cases and chain of custody

- **Delivers:** an accession marked as a legal case, with its specimens' custody events (who handed
  over to whom, when, the seal), signed with the password; a custody record as PDF.
- **Depends on:** Specimens, condition on receipt and rejection.
- **Port from:** OpenBGA Environmental LIMS `receipt/models.py` (`CustodyEvent`) and
  `commercial/custody_pdf.py`.
- **Leaves out:** forensic procedures.

### Holds on results and affected reports

- **Delivers:** a hold placed by a supervisor on orders, a run or a test for a period, with a reason
  and an optional reference to a nonconformance kept elsewhere; held results cannot be reviewed or
  released; and a list of released reports and their recipients that contain results of a chosen test
  or run between dates. It adds Holds in force (holds whose period includes today, with the number
  of orders they hold) as at risk on the Laboratory supervisor dashboard, opening the list of holds
  filtered to them.
- **Basis:** ISO/IEC 17025:2017 §7.10 (nonconforming work), as reproduced in the FDA and Vet-LIRN
  white paper (2022).
- **Depends on:** Amended reports; Laboratory supervisor dashboard.
- **Leaves out:** nonconformance and corrective action records ([open decision](#open-decisions) 10).

### Method register with approval status

- **Delivers:** a method behind each test with its approval status (in development, approved,
  retired), the date approved and by whom, and its evidence attached; ordering a test whose method is
  not approved is refused; retired methods' records kept.
- **Basis:** ISO/IEC 17025:2017 §7.2.1.5 and §7.2.2 (methods verified or validated before use), as
  reproduced in the FDA and Vet-LIRN white paper (2022). Read the cited text again before building.
- **Depends on:** Test catalog with result components.
- **Port from:** OpenBGA QM LIMS `catalog/evidence.py`.
- **Leaves out:** validation studies and their statistics.

### Earlier results for an animal

- **Delivers:** an animal's accessions and earlier results of the same component shown at entry,
  review and on the animal's page, and optionally the last values printed in the report.
- **Depends on:** Release preliminary and final reports.
- **Leaves out:** charts; results from other laboratories.

### Export outbox and resend

- **Delivers:** an export outbox written in the same transaction as a release or amendment, for each
  export target the administrator sets up: message kind, target, the version it is built from, the
  payload's checksum, state, attempts, next attempt, last error class; resend with a reason; and an
  administrators' page of what was sent and what failed.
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
  the laboratory's certificate; acknowledgements recorded.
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
| 1 | Accession number format | Two-digit year, a hyphen and a six-digit sequence that starts again each year (`26-000123`), with an optional prefix of up to four letters the administrator sets. Specimens extend it (`26-000123-1`, `26-000123-1.2`), report versions too (`26-000123-R2`) |
| 2 | Whether the product ships reference intervals | No. The laboratory enters its own; the demonstration's are invented and marked |
| 3 | Whether review and release ask for the password again | No: they record the account and time. Pathologist sign-out asks for it, as a sign-off |
| 4 | Who sees an accession in the portal | The submitting organization, narrowed to its sites when its access is; other organizations only when named as portal recipients |
| 5 | Whether reports travel by email | No: email carries a notice with no results and a portal link |
| 6 | Whether the product ships a reportable-disease list | No. The laboratory enters its own with the source it cites |
| 7 | Whether the product ships a breed list | No. Species names ship; breeds are entered or imported by the laboratory |
| 8 | Whether the product ships UCUM codes for its starter units | No. The UCUM code column is filled by the laboratory |
| 9 | Whether to pursue NAHLN messaging and practice-system messaging | Later, each waiting for a partner willing to test it |
| 10 | Which OpenBGA product keeps nonconformance, equipment and proficiency records for a veterinary laboratory | OpenBGA Lab Ops keeps nonconformance and corrective action; this product keeps holds and lists of affected reports; equipment and proficiency are exploring |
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
| [APHIS, NAIS Program Standards and Technical Reference, v2.1](https://www.cdfa.ca.gov/ahfss/animal_health/pdfs/nais/program_standard_and_technical_reference10-07.pdf) (October 2007) | 2026-12-09 | Section III gives the ISO 7064 MOD 37,36 check character for premises identification numbers: character values (Table A-2), steps and the worked number 104G7M3 (Table A-4). A copy kept by the California Department of Food and Agriculture; the program it served has ended, the algorithm is the one the CFR names |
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
