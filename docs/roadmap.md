# OpenBGA Veterinary LIMS roadmap

When a practice calls about a pending test, you can find the submission by the practice's own
reference. [Check the specimen](#accessioning-and-specimen-tracking) and see which
[report version](#independent-review-and-reports) the practice can open in the client portal.

[Built](#built) covers what veterinary diagnostic labs can use today. [Next](#next) and
[Later](#later) list planned features in priority order. The project needs feedback on the
ideas under [Exploring](#exploring). Priorities can change and there are no promised dates.

## Built

Your laboratory sets its own policies. [References to standards](#what-the-planned-work-claims)
explain which records the software supports. They do not establish accreditation or compliance.

### Accessioning and specimen tracking

When a practice sends several specimens for one animal, staff record one
[accession](workflows.md#receive-an-accession) for the submission. Each specimen has its own
identifier and receipt decision. If staff accept one with a deviation, its statement follows
the affected results onto the report.

| Feature | How it works |
| --- | --- |
| Client organizations | Keep an account number, sites, responsible contacts and a timeline for each client. Clients include practices, producers, animal owners, agencies, shelters, zoos, research institutions and referring laboratories. |
| Animals and their identifiers | Find an animal by name, laboratory number (such as `AN-000123`), microchip, ear tag or the client's identifier. Staff confirm duplicates within an organization. The animal's record keeps its species, breed, sex, age or birth date, markings and owner details. Numbers are never reused, even after deactivation. |
| Accessions with their animals | Client services or a supervisor records who sent the specimens, who owns the animals, who pays and where and when collection and receipt took place. Each accession keeps the client's reference, clinical history, testing purpose, priority and a copy of each animal's details at collection. Staff must give a reason to correct or cancel it. The lab assigns a unique number such as `26-000123` from a yearly sequence with an optional prefix. |
| Premises on client sites | Select a collection site belonging to the submitter or owner. The lab can record a premises identification number and location identifier, both printed on the report. The software checks the premises number's check character and prevents duplicates among the organization's active sites. |
| Specimens, condition on receipt and rejection | Record the animal, specimen type, containers, collection date, coolant and any damage. Staff can leave a decision pending, accept a specimen, record a deviation and client consultation, or reject it with a reason. Corrections keep earlier values. Each identifier, such as `26-000123-1`, stays with that specimen. These records support ISO/IEC 17025:2017 §7.4.2 and §7.4.3. |
| Specimen labels and scanning | [Print labels](workflows.md#specimen-labels-and-scanning) with the specimen ID in text, Code 128 and QR formats, the animal's name and number and the specimen type. The lab sets the size. The system records every print and reprint and excludes rejected specimens and cancelled accessions. Scan or type the ID to open the record. |
| Aliquots, blocks, slides and other derived specimens | [Trace a slide to its block](workflows.md#record-a-derived-specimen) and back to the original specimen. Each aliquot, cassette, block, slide, isolate or extract has its own tests, date and identifier based on its parent, such as `26-000123-1.2`. |
| External identifiers on accessions, animals and specimens | Look up a record by a practice's requisition number, a referral lab's accession number or a state identifier. Staff record the source and scheme. Searches ignore spaces and case. Corrections require a reason and keep the earlier value. The LIMS does not retrieve records from those systems. |

### Test catalog and reference intervals

A laboratory can use different [reference intervals](workflows.md#reference-intervals) for
animals of the same species. A supervisor can preview which interval applies to an animal on
the collection date. The laboratory supplies its own limits.

| Feature | How it works |
| --- | --- |
| Species and breeds | Setup loads 17 common species. The lab can add species, scientific names, taxonomic groups and breeds, and specify which sex values apply. Species codes stay fixed. Retired species and breeds remain on existing records. |
| Sections, specimen types and units | Assign a lead supervisor to a section. Record the container, coolant and whether a specimen type can be divided. Reports use the lab's exact unit symbols. Staff can add UCUM codes. Retiring a code keeps it on earlier records. |
| Test catalog | [Define each test](workflows.md#the-test-catalog) by section, species and specimen type. Set the turnaround target, submitter notes and the order in which numbers, choices or text appear on the report. Staff can filter the catalog. Each order keeps the test revision used when it was placed, even if the lab later changes or retires the test. |
| Official tests and regulatory form fields | [Record paperwork for each animal and test](workflows.md#official-paperwork). Supervisors choose the form number, edition, required details and maximum days from draw to receipt. Missing or outdated paperwork stops ordering, including a whole panel. The report shows the form number, edition and individual serial used on each order. |
| Reference intervals | For each numeric result, record the limits, unit, source and effective dates by species. More specific matches take priority by breed, then age range, then sex. The LIMS refuses a tie. Staff give a reason to correct a source or end an interval. The demo uses invented limits. |
| Code maps | Supervisors and administrators can [map local codes](workflows.md#code-maps-to-external-terminologies) to external systems, including LOINC and SNOMED CT. Record the release and dates, preview a CSV import and see which records still need a map. Only one mapping per record and system can apply on a given day. The lab supplies its own terminology. |

### Worklists and result entry

A technologist opens the section worklist to find urgent orders and see how long others have
waited. Each order shows the specimen and the animal it belongs to. Staff can
[enter results](workflows.md#enter-results) from the worklist or the accession.

| Feature | How it works |
| --- | --- |
| Order tests on specimens | The catalog offers tests for the animal's species and the accepted specimen's type. Staff must explain exceptions. Each order records who requested it and whether it is routine or STAT. Only one order for the same test can be open per specimen. Staff can cancel it with a reason before result entry. |
| Panels | Order a group of tests in one step. The LIMS places every order in the panel or none. Each order keeps the panel revision. Staff can cancel individual tests with a reason. |
| Turnaround targets and overdue work | Supervisors and administrators set working days, holidays and business-day targets by test. Staff can open orders due today or overdue in a section and compare turnaround by test and receipt month. |
| Enter results with species reference intervals | Record a number as typed, including a `<` or `>` qualifier, select a value, enter text or give a reason for a test line left undone. The LIMS preserves the interval and flags high or low values. If no interval matches, it says so. It skips comparisons across different units. Each change retains the previous value and reason. Every line needs a value or reason before completion. |

### Independent review and reports

In the [public demo](https://openbga-veterinary-lims.onrender.com/), sign in as
`demo_client` and search Reports for `CAH-8904`. The preliminary PDF shows the reviewed serum
results and lists the second test as pending. The final PDF includes both tests. The practice
can still open the preliminary version and see which report replaced it.

| Feature | How it works |
| --- | --- |
| Independent review of results | A staff member with **Can review and release results** checks the values, flags, intervals, comments and history. Anyone who entered or changed a value on the order cannot review it. Acceptance locks the results. A return sends them back with a reason. The review queue puts STAT orders first. The lab keeps a record of who reviewed each order and when. |
| Release preliminary and final reports | An authorized reviewer can [release a preliminary report](workflows.md#release-a-report) with reviewed results while other orders or specimen decisions are pending. Final release requires a decision on every specimen and review or cancellation of every order. Each version has its own number, such as `26-000123-R1`, and names the versions it replaces. The lab keeps the exact PDF and data with their checksums. The report identifies the animals, specimens, deviations, tests, reviewers and person who released it. These records support AAVLD Requirements 2018-07 §5.10.8 and ISO/IEC 17025:2017 §7.8.2.1. |

### Client portal and dashboards

When a practice checks the portal, it can see which submissions are still at the laboratory.
On the lab side, a supervisor can compare monthly rejection rates and follow a
[dashboard](workflows.md#the-dashboard) link to the records behind the figures.

| Feature | How it works |
| --- | --- |
| Reports in the client portal | A Reports page in the client portal lists the accessions the portal account may see: its organization's as submitter, narrowed to the sites they were submitted from when the account's access is narrowed. Each row shows number, client reference, animals, date received and status, and the current report opens in one tap; on a phone the rows stack. Each accession shows its released versions to read and download, the current one marked and replaced ones marked as replaced. Nothing unreleased is shown. Each download is an access record. Another organization's accession, version or file answers as not found |
| Client portal home with work and reports | Above the organization's details, two counts, each one row and one tap to the Reports list filtered to it. New reports: accessions whose current report version, released in the last 30 days, this account has not opened, by its access records. At the laboratory: accessions neither cancelled nor final, with the part that is preliminary and the oldest date received. Both come from two aggregate queries over what the account may see. An account with no access in force reads that the laboratory has given it none. No animal name, owner name or result is on the home page |
| Laboratory supervisor dashboard | A row for each section the person leads, as on the bench, with the orders placed outside the catalog's rule as one more part. A person who leads none sees every section, and the page says so. At risk: specimens not decided since before today, and deviations without client consultation. Receipt outcomes for this month and the last, in the laboratory's calendar months: specimens decided, rejected and accepted with a deviation, as counts and shares, with the five most used rejection reasons. A table of the last twelve whole months has the rejected share drawn as a line. Every count opens the Specimens list. The records support ASVCP 3.0 (2019) Section 2 Table 2, AAVLD Requirements (2018-07) §4.12.2 g and ISO/IEC 17025:2017 §8.9.2 h |
| Dashboards by role | Staff with several roles can switch dashboards. Client services can find accessions received today, accessions missing specimens, pending receipt decisions, deviations without client consultation and organizations without active contacts. The records support AAVLD Requirements (2018-07) §5.8.3 and §5.8.4 and ISO/IEC 17025:2017 §7.4.3. |
| Bench dashboard for technologists | Technologists and pathologists see open orders by section, with STAT work first and the oldest waiting time. Open a queue for urgent, overdue or due-today orders. A retired section stays visible until its orders are complete. |
| Administrator dashboard | Check when scheduled jobs last ran successfully, see failed and pending email notices, and open the current announcements. |

### Client access and audit records

If a practice has two clinics, the lab can limit a portal user's access to one. That person sees
[reports for submissions from that clinic](workflows.md#what-a-portal-account-sees).
The lab can set a date for access to end.

| Feature | How it works |
| --- | --- |
| Client portal | Each portal account belongs to one organization. The lab grants access to all its sites or only selected ones. Portal accounts have no staff roles. |
| Accounts and sign-in | The lab creates staff and portal accounts and sets sign-in and session rules. Staff can link an existing account to the lab's OpenID Connect provider. The system supports authenticator apps, recovery codes, sign-in history, session lists and deactivation records. |
| Roles and capabilities | The server checks staff roles for each action. Separate permissions, such as review and release, can go to a person or group. Personal grants can expire. |
| Audit and access records | The change history records who did what and keeps earlier entries. Access records show what someone opened. Sign-offs preserve the signed content and its checksum. |
| Laboratory profile | Administrators manage the laboratory's name, address, contacts, logo, certificates and retention statement. |
| Application shell | Use a phone or desktop in light or dark mode. Staff can filter lists and save layouts and page sizes. |
| Platform | Page help, announcements and What's new are available in the application. Attachments undergo inspection and get checksums. Scheduled jobs retry queued email. The demo resets with invented records. |
| Release checks | Pull requests into `main` get application and migration checks. Pushes to `main` get a container test. Developers run unit and browser tests locally or on GitHub. Security checks run weekly and on relevant changes. |

## Next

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

- **Delivers:** Supervisors and administrators could check how often each section finished orders
  on time and open the records behind any figure. A Laboratory indicators page on the supervisor
  dashboard would show a table and line chart for each measure, with the last 12 full months and
  the current month to date in the lab's time zone.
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

### Assistant access (MCP), part 1: connections

- **Delivers:** a Model Context Protocol server inside the application, off until an administrator
  switches it on, through which a person connects an AI assistant that then acts as that person and
  as nobody else. An Assistant access page for administrators holds the switch; the staff roles that
  may connect and whether portal accounts may, none at the start; the assistants allowed, as hosts
  whose client metadata documents are accepted and as clients registered by hand with their redirect
  addresses, also none at the start, so nobody connects until the laboratory names a role and an
  assistant; the longest life of a connection, 1 to 90 days and 30 at the start; the days without
  use after which a connection ends, 1 to 30 and 7 at the start; and the calls a connection may make
  in a minute, 60 at the start. Each change asks again who is making it, takes a reason and is
  recorded. While the switch is off, the server's address and its discovery addresses answer as not
  found, and switching it off ends every connection. To connect, a person signs in as they always
  do, through single sign-on where their account uses it and with the second factor their account
  needs, confirms it is them, and approves a page that names the assistant, the host they will be
  sent back to, with a warning when that is their own computer, and what the assistant will be able
  to read. The application is the authorization server for this one address: authorization code with
  PKCE (S256) only, redirect addresses matched exactly, the issuer returned with the code, tokens
  issued for this deployment's address and refused when issued for another, kept only as digests, an
  access token good for at most 15 minutes and a refresh token replaced at each use, where a
  replaced one presented again ends the connection. A client's metadata document is fetched over
  HTTPS, from public addresses only, without following redirects, within a size and a time limit.
  Each person sees their connections on their account pages, with the assistant, the day approved,
  the last use and the end, and ends any of them; administrators see every connection and end one
  with a reason. The server speaks the current revision of the protocol over HTTPS with one JSON
  answer to each request, no session and no stream, checks the request's headers against its body
  and its origin against the deployment's hosts, and also answers clients of the earlier revisions
  that open with a handshake. Each call is checked as the person stands at that moment: an account
  that is deactivated, no longer holds a role allowed to connect, has a password marked as
  compromised, lacks a second factor its rule requires, or whose portal access has ended gets no
  answer, and the application's session cookies are never accepted at this address. In this part an
  assistant can ask one thing, whom it acts for: the person's name and roles, the organization of a
  portal account, the laboratory's name and which kinds of look-up the connection may use. Nothing
  from an accession or any other record leaves. Each approval, refusal, renewal, ended connection
  and call is recorded, append-only, with the account, the connection and its assistant, what was
  asked for by name, the outcome and the request identifier, never the content of a request or of an
  answer; an administrators' page lists these records by person, assistant and date and exports
  them. The Security settings page states whether assistant access is on and who set it, and the
  safeguards reference says what the application does.
- **Basis:** the Model Context Protocol specification, revision 2026-07-28: one address that accepts
  POST and answers in JSON, no session, a discovery call every server answers, request headers that
  match the body, and authorization as an OAuth 2.1 resource server with protected resource metadata
  (RFC 9728), authorization server metadata (RFC 8414), resource indicators (RFC 8707), the issuer
  in the authorization response (RFC 9207) and client ID metadata documents (an Internet-Draft, not
  yet a standard); the same revision deprecates registration of clients by the clients themselves.
- **Depends on:** nothing unbuilt. The public demonstration allows no assistant unless its operator
  names one in a deployment setting, so the tests stand in for a connection.
- **Port from:** OpenBGA Lab Ops, assistant access, part 1, where it is built. Where it is not,
  build it here to the behaviour its roadmap states, so that one product can port from the other.
- **Leaves out:** look-ups of records, which are part 2; registration of clients by the clients
  themselves; tokens a person copies into a client by hand; the protocol's resources, prompts,
  subscriptions and streams; assistants approved through the laboratory's identity provider, which
  is being explored; and a model the application calls itself, which is [not planned](#not-planned).

### Assistant access (MCP), part 2: look-ups

- **Delivers:** look-ups an assistant makes as the person, each with fixed wording, a described
  input and a described answer. For staff: find accessions by number, client organization, status,
  purpose and date received, and open one with its animals, its specimens and their receipt
  decisions, and its ordered tests; find animals by name or identifier and open one; read a
  section's worklist; find and open the results of an order with their reference intervals and
  flags, its review, and the report versions of an accession with their status; find a record by an
  identifier from another system; read the test catalog and its reference intervals; and find client
  organizations by name or code and open one with its sites. For portal accounts, where the
  laboratory lets them connect: the accessions the portal lists for them and the released report
  versions of each, with nothing unreleased. The list of look-ups an assistant is given is the list
  that person may use at that moment. Every look-up applies the rules of the page that shows the
  same record: role, capability, and for a portal account its organization and sites. A record the
  person may not open, another organization's included, answers as not found. Answers come in pages
  of at most 50 rows in a stated order, and each record carries the address of its page in the
  application. Every field a look-up can return is declared in one class: record facts (numbers,
  statuses, species, breeds, sex and age, specimen types, tests, results with their units and flags,
  dates, and organizations by name and code); owner and submitter details (an owner's name, a
  veterinarian's licence, the names, addresses, emails and telephone numbers of contacts and sites);
  premises and location identifiers; and text people wrote (history, deviation and rejection notes,
  comments and markings). Record facts are returned when a look-up is on. The other three classes
  are settings on the Assistant access page, each off at the start. A field with no class is never
  returned, and a test fails the build when a look-up would return one. The administrator also
  switches each group of look-ups on or off (accessions and specimens, animals, orders and
  worklists, results and reports, the catalog, client organizations), and the page lists, for every
  look-up, the fields it returns under the settings as they stand, from the declarations the server
  itself uses. The wording of a look-up and the server's instructions to an assistant are fixed text
  in the code and never contain anything from a record. Each look-up is recorded as in part 1, with
  the record opened or the number of rows returned and the classes included, never the search text
  or what was returned.
- **Basis:** the Model Context Protocol specification, revision 2026-07-28, on tools (inputs
  validated, access controlled and calls limited by the server; the list of tools may differ with
  the authorization presented; a described answer is checked against its description). Animal
  records are not human patient records (45 CFR §160.103), and owners, producers and veterinarians
  are still people, so their details are a class of their own that starts off.
- **Depends on:** assistant access, part 1; Release preliminary and final reports, for the look-ups
  of results and reports; Reports in the client portal, for the portal account's look-ups.
- **Port from:** OpenBGA Lab Ops, assistant access, part 2, where it is built, for the declaration
  of fields in classes, the settings and the record of each look-up.
- **Leaves out:** report files, attachments and labels; the history of a record and the records of
  who opened it; accounts, roles and settings; counts and indicators, which belong to the pages that
  define them, so assistant access adds no figure of its own; search across all text; and every
  change, which stays in the application ([open decision](#open-decisions) 14). As later items add
  record types, each says which look-up and class it adds.

### Add-on tests after receipt

- **Delivers:** If a practice asks for another test on an accepted specimen, staff would record
  who requested it, when and by which channel (phone, email or portal message). The record would
  identify who checked that enough specimen remained. A request after final release would reopen
  the accession. The new final report would name the version it replaces.
- **Basis:** AAVLD Requirements, version 2018-07, §5.10.10 (a new report references the one it
  replaces).
- **Depends on:** Order tests on specimens; Amended reports.
- **Leaves out:** requests for add-ons from the portal; charging for them.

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

- **Delivers:** For a submission covering many animals of one species, staff could paste or upload
  a CSV with one identifier or tube number per animal and optional name, sex and age. A preview
  would identify rows to correct before import. Each animal would have one specimen and the same
  tests. Staff could enter results down a column and print one row per animal on the report.
- **Depends on:** Order tests on specimens.
- **Port from:** OpenBGA Environmental LIMS `dataimport/importing.py` (a preview run inside a
  rolled-back transaction, then all rows or none).
- **Leaves out:** animals of several species in one upload.

### Pooled specimens

- **Delivers:** Staff could record which animals contributed to each pool on an accession, up to
  the test's pool size limit. The result would belong to the pool. The report would list each
  pool and its members.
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

- **Delivers:** A practice could list the animals and specimens, select tests offered for each
  species and print a requisition with a QR code. The portal would keep the request history.
  Receipt would still be a separate step. Client services would compare the shipment with the
  request and correct any differences when opening the accession.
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

### Multiple languages

- **Delivers:** the staff interface, client portal, reports and notifications in the ten most widely
  spoken languages by total speakers: English, Mandarin Chinese, Hindi, Spanish, Standard Arabic,
  French, Bengali, Portuguese, Indonesian and Urdu, with right-to-left layout for Arabic and Urdu.
  The application is in English today.
- **Basis:** Ethnologue 200, 2026 edition.

## Exploring

The project needs input from labs on automatic result verification and orders from practice
software. None of these ideas is scheduled.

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
- For assistant access: a submission request that a client's assistant prepares for the client to
  send from the portal, files sent to an assistant, and assistants approved through the laboratory's
  identity provider instead of one person at a time.

## Not planned

| Left out | Why |
| --- | --- |
| Practice management, appointments and medical records of a clinic | The LIMS tracks submissions to the lab. The clinic keeps its appointment book and medical records in its practice system. |
| In-clinic analyzer software | The LIMS does not operate clinic analyzers. |
| Surveillance and herd databases of animal health authorities | The authorities maintain these databases. Sending selected results is [planned](#nahln-results-message) and depends on a partner laboratory. |
| Payments, ledgers, statements and collections | These stay in the lab's accounting system. An [invoice export](#accounting-export-of-issued-invoices) is planned. |
| Document control, training records, internal audits and corrective action | OpenBGA Lab Ops keeps quality records for a laboratory |
| Studies under Good Laboratory Practice and controlled-substance records | Different records with their own rules; not asked for by evidence |
| AI features inside the application, where it would call a model to draft, interpret, sort or decide | Not asked for by evidence, and they add a data processor the laboratory did not choose. Assistant access is a different thing: the application calls no model, and the laboratory chooses which assistant, if any, may connect |
| Reviewing, releasing or signing out through an assistant | Review, release and sign-out are a person's acts in the application. No look-up reaches them |
| Several laboratories in one installation | One laboratory per installation |
| Hosting, backups, network controls and physical safeguards | They belong to whoever deploys. See [operations](operations.md) |

## Why this order

The lab can already release reports to the submitting practice. A planned amendment would let
staff correct a released result while preserving the original report. The plan covers this
before adding more ways to send reports.

Each new dashboard count follows the work it measures. For example, a monthly count of amended
reports depends on the ability to issue an amendment. New workflows add counts to the dashboards
of the people responsible for them.

Later work includes more result types, instrument files, groups of animals and pooled specimens.
Referral and billing precede requests from the client portal, which complete the first version.
The plan then covers staff authorization, retention and custody. Interfaces
depend on an export queue and, where specified, a partner laboratory.

Assistant access was added on 2026-12-09 ([open decision](#open-decisions) 12). People who use an AI
assistant for their work want it to look up an accession, a specimen or a result without copying
text by hand, and the Model Context Protocol is the common way an assistant connects to an
application. The server is part of the application, is off until the laboratory switches it on, and
acts as the signed-in person with that person's permissions. Its two items lead Later ([open
decision](#open-decisions) 13), so that the journey in Next is complete first and a look-up can
reach results and reports. Connections come first, with nothing from a record leaving, then look-ups
of what the person may already open. The laboratory decides which assistants connect and what they
receive, because whoever runs an assistant holds what is sent to it: the list of allowed assistants
starts empty, and owner and submitter details, premises numbers and text people wrote start off.
Each call is checked as the person stands at that moment, by the rules of the page that shows the
same record. Nothing is ordered, entered, reviewed or released through an assistant, and assistant
access adds no figure of its own.

Roadmap priorities reviewed 2026-12-08.

## What the planned work claims

OpenBGA Veterinary LIMS records staff actions and blocks steps taken out of order. Today's
features and planned work do not make a laboratory accredited, compliant, certified, approved or
validated. Each citation identifies a clause that a particular record supports.

The laboratory keeps animal records. Protect the people involved by collecting only the contact
details the work requires. Keep those details out of email notices, logs and audit records. The
repository, demo, tests and screenshots use invented records.

Reference intervals, breakpoints, reportable-disease lists, retention periods, turnaround targets
and prices are the laboratory's settings. The product ships none as a default, and the
demonstration's values are marked as such. A proposal, or a rule not yet in force, is named as such.

## How work is taken from this list

Each item describes one task. "Basis" identifies the relevant rule or standard.
[Sources](#sources) lists the texts and review dates. Read the cited text again before building,
especially where the project has relied on excerpts or a secondary source.

An item is ready when everything under "Depends on" is built and it has no "Skip until" line.

- Take the first ready item in Next, then in Later. Never take an Exploring item.
- Skip items marked "Skip until" while they need a decision, input from a laboratory, a licence,
  new spending or access.
- Where an [open decision](#open-decisions) has a default, build to the default.

Before moving an item to Built, check it in the public demo with synthetic records on a phone and
a desktop, in both themes. Verify that the server checks permissions for every step and records
each change in the audit trail. Include tests, a browser journey, page help, a changelog entry
and demonstration records.

"Leaves out" sets the boundaries of the item. Where an item names another project's code, read it
at the specified Git revision. Reuse the mechanism and keep the vocabulary and rules specific to
veterinary laboratories. When an item ships, move it to the appropriate section of Built and
update [product scope](product.md) and [workflows](workflows.md) in the same change.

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
| 12 | Whether an AI assistant may connect to the application | Decided 2026-12-09: yes, through a Model Context Protocol server that is off until the laboratory switches it on and acts as the signed-in person. The application still calls no model itself |
| 13 | Where assistant access sits in the order | Two items at the head of Later, after the journey in Next is complete. The maintainers can move them |
| 14 | Whether an assistant may change anything | No. Ordering, receipt, results, review and release stay in the application. A request prepared by a client's assistant is being explored |

## Sources

Regulatory texts are United States federal sources unless a row names another. They explain why an
item exists and say nothing about what a particular laboratory must do. Each laboratory identifies
the rules, accreditation and contracts that apply to it.

| Source | Read | Note |
| --- | --- | --- |
| [FDA CVM Vet-LIRN and AAVLD white paper: Comparison of AAVLD Requirements 2021 and ISO/IEC 17025:2017](https://aavld.memberclicks.net/assets/1_Oasis2020/Accreditation/Accreditation_Explained/FDA%20White%20Paper._Accreditation%20of%20VetLIRN%20Laboratories_Comparison%20of%20AAVLD%20Requirements-2021%20and%20ISO%2017025-2017.pdf) (2022-08-15) | 2026-12-08 | Reproduces ISO/IEC 17025:2017 clauses beside the AAVLD Requirements 2021. The licensed ISO text and the current AAVLD document were not read, so clause numbers can differ |
| [AAVLD Requirements for an Accredited Veterinary Medical Diagnostic Laboratory](https://www.aphis.usda.gov/animal_health/nahln/downloads/AAVLD%20Requirements%202018.pdf), AC-1, version 2018-07 | 2026-12-08, read again 2026-12-09, 2026-12-10 and 2026-12-11 | §5.10.8 to §5.10.10 (interim, final, supplementary and replacement reports); §4.12.2 (inputs to management review, among them changes in the volume and type of work, client feedback and complaints); §5.8.3 and §5.8.4 (departures recorded at receipt, the client consulted when a specimen's suitability is in doubt). A later version exists and was not readable |
| [ASVCP Guidelines: Principles of Quality Assurance and Standards for Veterinary Clinical Pathology, version 3.0](https://repository.up.ac.za/bitstream/handle/2263/76138/Arnold_ASVCP_2019.pdf) (2019), Vet Clin Pathol, doi 10.1111/vcp.12810 | 2026-12-09, read again 2026-12-11 | Section 2, Table 2: quality indicators with how often to monitor them (workload, suboptimal samples, turnaround and complaints at least monthly). Section 12, Table 2: post-analytical indicators, among them reports delivered outside the turnaround time and corrected or amended reports. Read in the University of Pretoria repository's copy; guidance, not a requirement |
| [USDA VS Form 10-11 and instructions, May 2023](https://www.reginfo.gov/public/do/DownloadDocument?objectID=132832501) and [US 9 CFR §71.22](https://www.ecfr.gov/current/title-9/chapter-I/subchapter-C/part-71/section-71.22) | 2026-12-12 | Administrative fields in the blank form include animal identity, markings, home premises and veterinarian accreditation. The federal text was checked through 2026-12-10. Each laboratory specifies its own edition, fields and time limit. The software does not complete government forms. |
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
| [Ethnologue 200](https://www.ethnologue.com/insights/ethnologue200/), 2026 edition | 2026-12-13 | Languages ranked by total speakers. The ten planned are its first ten |
| Published submission forms, user guides and fee lists of United States veterinary diagnostic laboratories | 2026-12-08 | Read for the fields a submission carries, receipt and rejection practice, report kinds and fees. Not named here, since this page describes no particular laboratory; the maintainers' research notes list them |
| For assistant access: the [Model Context Protocol specification](https://modelcontextprotocol.io/specification/2026-07-28), revision 2026-07-28, with its [changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) and [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) pages and its [security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices); [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html), [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414.html), [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html), [RFC 9207](https://www.rfc-editor.org/rfc/rfc9207.html) and the Internet-Drafts [draft-ietf-oauth-v2-1](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/) and [draft-ietf-oauth-client-id-metadata-document](https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/) | 2026-12-09 | A specification that changes: the revision before it, 2025-11-25, opened with a handshake and kept sessions. The RFCs were read as the specification cites them, not in full. Read the current revision again before building |
