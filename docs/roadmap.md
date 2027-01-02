# OpenBGA Veterinary LIMS roadmap

When a practice calls about a pending test, you can find the submission by the practice's own
reference. [Check the specimen](#accessioning-and-specimen-tracking) and see which
[report version](#independent-review-and-reports) the practice can open in the client portal.

[Built](#built) covers what veterinary diagnostic labs can use today. [Next](#next) shows
current development priorities and [Later](#later) lists longer-term plans. The project needs
feedback on the ideas under [Exploring](#exploring). Priorities can change and there are no promised dates.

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
| Herds, flocks, pens and tanks as subjects | [Record a group](workflows.md#record-a-group) at a client’s premises with a permanent number, kind, species and production class. At receipt, choose one group and record the numbers in the group, affected and dead. Blank means unknown. Each accession keeps its own copy of the group and premises details. Specimens and results belong to the group, which the report names alongside its counts. |
| Accessions with their animals | Client services or a supervisor records who sent the specimens, who owns the animals, who pays and where and when collection and receipt took place. Each accession keeps the client's reference, clinical history, testing purpose, priority and a copy of each animal's details at collection. Staff must give a reason to correct or cancel it. The lab assigns a unique number such as `26-000123` from a yearly sequence with an optional prefix. |
| Many animals on one accession | [Preview a list of up to 100 animals](workflows.md#receive-many-animals) of one species, pasted or uploaded as CSV. Check each identifier or tube number before receiving one accepted specimen per animal and the same tests for all. Staff enter results by column and read a row per animal on the report. |
| Pooled specimens | [Record an existing pool](workflows.md#record-an-existing-pool) using its external identifier and an ordered list of individual specimens on the accession. The laboratory supplies a member limit for each eligible test. The report attributes the result to the pool and lists its members. |
| Premises on client sites | Select a collection site belonging to the submitter or owner. The lab can record a premises identification number and location identifier, both printed on the report. The software checks the premises number's check character and prevents duplicates among the organization's active sites. |
| Specimens, condition on receipt and rejection | Record the animal or group, specimen type, containers, collection date, coolant and any damage. Staff can leave a decision pending, accept a specimen, record a deviation and client consultation, or reject it with a reason. Corrections keep earlier values. Each identifier, such as `26-000123-1`, stays with that specimen. These records support ISO/IEC 17025:2017 §7.4.2 and §7.4.3. |
| Legal cases and chain of custody | [Mark a legal case](workflows.md#legal-cases-and-chain-of-custody) and record each specimen's transfers. A staff member signs the parties, time and seal with a fresh password. The private PDF includes corrections, reasons and original entries. |
| Specimen labels and scanning | [Print labels](workflows.md#specimen-labels-and-scanning) with the specimen ID in text, Code 128 and QR formats, the animal or group name and number and the specimen type. The lab sets the size. The system records every print and reprint and excludes rejected specimens and cancelled accessions. Scan or type the ID to open the record. |
| Aliquots, blocks, slides and other derived specimens | [Trace a slide to its block](workflows.md#record-a-derived-specimen) and back to the original specimen. Each aliquot, cassette, block, slide, isolate or extract has its own tests, date and identifier based on its parent, such as `26-000123-1.2`. |
| Specimen storage, retention and disposal | [Review retention records](workflows.md#specimen-retention) for individual specimens, including derived records. Staff record dated location references and past disposal events. The lab sets each test’s period and can define a longer one for an explicit positive classification. The Technologist dashboard opens the due list. Earlier entries stay in history. |
| External identifiers on accessions, animals and specimens | Look up a record by a practice's requisition number, a referral lab's accession number or a state identifier. Staff record the source and scheme. Searches ignore spaces and case. Corrections require a reason and keep the earlier value. The LIMS does not retrieve records from those systems. |

### Test catalog and reference intervals

A laboratory can use different [reference intervals](workflows.md#reference-intervals) for
animals of the same species. A supervisor can preview which interval applies to an animal on
the collection date. The laboratory supplies its own limits.

| Feature | How it works |
| --- | --- |
| Species and breeds | Setup loads 17 common species. The lab can add species, scientific names, taxonomic groups and breeds, and specify which sex values apply. Species codes stay fixed. Retired species and breeds remain on existing records. |
| Sections, specimen types and units | Assign a lead supervisor to a section. Record the container, coolant and whether a specimen type can be divided. Reports use the lab's exact unit symbols. Staff can add UCUM codes. Retiring a code keeps it on earlier records. |
| Test catalog | [Define each test](workflows.md#the-test-catalog) by section, species and specimen type. Set the turnaround target, submitter notes and the order in which result lines appear on the report. Staff can filter the catalog. Each order keeps the test revision used when it was placed, even if the lab later changes or retires the test. |
| Official tests and regulatory form fields | [Record paperwork for each animal and test](workflows.md#official-paperwork). Supervisors choose the form number, edition, required details and maximum days from draw to receipt. Missing or outdated paperwork stops ordering, including a whole panel. The report shows the form number, edition and individual serial used on each order. |
| Method register with approval status | [Record methods and evidence](workflows.md#test-methods). An independent supervisor or pathologist approves a method. Staff see the approver and date, and can still read retired methods. New orders require an approved method for every test, including panel members. |
| Reference intervals | For each numeric result, record the limits, unit, source and effective dates by species. More specific matches take priority by breed, then age range, then sex. The LIMS refuses a tie. Staff give a reason to correct a source or end an interval. The demo uses invented limits. |
| Catalog and reference data import from CSV | Supervisors and administrators can [preview, import and export](workflows.md#catalog-csv-files) species, breeds, specimen types, units, tests with components, panels and reference intervals. Each file saves all its changes together. The starter files identify their invented examples. |
| Code maps | Supervisors and administrators can [map local codes](workflows.md#code-maps-to-external-terminologies) to external systems, including LOINC and SNOMED CT. Record the release and dates, preview a CSV import and see which records still need a map. Only one mapping per record and system can apply on a given day. The lab supplies its own terminology. |

### Worklists and result entry

A technologist opens the section worklist to find urgent orders and see how long others have
waited. Each order shows the specimen and the animal it belongs to. Staff can
[enter results](workflows.md#enter-results) from the worklist or the accession.

| Feature | How it works |
| --- | --- |
| Order tests on specimens | The catalog offers tests for the animal's species and the accepted specimen's type. Staff must explain exceptions. Each order records who requested it and whether it is routine or STAT. Only one order for the same test can be open per specimen. Staff can cancel it with a reason before result entry. |
| Panels | Order a group of tests in one step. The LIMS places every order in the panel or none. Each order keeps the panel revision. Staff can cancel individual tests with a reason. |
| Referral to another laboratory | [Track a referral](workflows.md#refer-an-order-to-another-laboratory) from the order to the returned report. Client services can see which orders lack a shipping date and which reports are past the laboratory's deadline. Staff keep the outside report and accession number with the original order. Released copies name the laboratory that performed the test. |
| Add-on tests after receipt | [Record an add-on](workflows.md#record-an-add-on-after-receipt) for an accepted specimen. Staff keep the requester's name, channel and time and confirm enough specimen remains. After a final report, the next version must be final and name the one it replaces. The reference to the previous report supports AAVLD Requirements 2018-07 §5.10.10. |
| Turnaround targets and overdue work | Supervisors and administrators set working days, holidays and business-day targets by test. Staff can open orders due today or overdue in a section and compare turnaround by test and receipt month. |
| Enter results with species reference intervals | Record a number as typed, including a `<` or `>` qualifier, select a value, enter text or give a reason for a test line left undone. The LIMS preserves the interval and flags high or low values. If no interval matches, it says so. It skips comparisons across different units. Each change retains the previous value and reason. Every line needs a value or reason before completion. |
| Titre results | A supervisor sets a dilution series and optional cutoffs by species. Each order keeps those settings. Staff record the reported dilution, including a `<` or `>` qualifier, and the result history keeps its exact reciprocal. Staff and clients with access can read the dilution and the saved interpretation on the released report. |
| Calculated results | A supervisor [sets a formula](workflows.md#set-up-a-calculated-result) for two numeric inputs on the same order. Each order keeps the operation (sum, difference, product or ratio), decimal places and rounding rule. Saving a changed input updates every result that depends on it. Staff can check the formula and exact inputs at entry, at review and in the order's history, even when the rounded result stays the same. |
| Critical results and the call log | Staff see results beyond the laboratory’s optional critical limits. The Technologist, Pathologist and Laboratory supervisor dashboards show the count without a call and the oldest mark. The [call log](workflows.md#record-a-call) keeps who gave which result revisions to whom, when, how and whether they were read back. A new critical revision returns to the list. |

### Runs and plate layouts

A technologist [sets up a run](workflows.md#set-up-a-run) that gathers the open orders of one test
for a set-up day, STAT first and then the oldest received, with the instrument named as text and the
operator. A run is a list of numbered positions or a 24, 48, 96 or 384-well plate whose wells fill
down each column. Named controls take a chosen well or the first free one.

| Feature | How it works |
| --- | --- |
| Gathering orders | Open orders of the test on accepted specimens are gathered or added by choice. An order is on one run at a time. Orders sent to a referral laboratory are left out. |
| Run sheet | Staff download the run's positions as CSV or as a PDF with the plate drawn as a grid of wells. Each download is recorded as an access to the run. |
| Results from the run | Staff enter one line of the test down the run's positions. Each value goes through normal result entry, with its interval, flag and history. Changes, completion and review stay on each order. |
| Corrections | The test, day, instrument, operator and layout stay as set up. Removing an order or a control keeps the position with who removed it, when and why. The order keeps any results and can go on another run. |

This feature leaves out an equipment register and scheduling of set-up days.

### Run controls and acceptance

A laboratory supervisor sets up [control materials](workflows.md#accept-or-reject-a-run) for a test,
with the laboratory's own range for each numeric line. Staff add a material to a run as a control and
record its values, and someone other than the run's operator accepts or rejects the run.

| Feature | How it works |
| --- | --- |
| Control materials | Each material belongs to one test and has a lowest value, a highest value or both for any numeric line. The product ships no ranges; the demonstration's are invented and say so. A change records a reason and keeps the ranges before it. |
| Control values | Each value is judged within or outside the material's range, or not evaluated without one, and keeps the range it was judged against. A correction is a further value with a reason. |
| Acceptance | Someone with a role that enters results, other than the operator, accepts the run once something is recorded on it, every order on it has each line entered, and every control value with a range is recorded and within it. The orders' results are reviewed only after acceptance. A decided run no longer changes. |
| Rejection | A rejection records its reason and takes every order off the run. A complete order goes back in progress, and the results saved on the run are entered again, on a new run or on the order, before the order is marked complete or reviewed. A new run holding such an order is accepted only once they are. An order removed from a run before its decision is treated the same way. |
| Dashboard | The Technologist dashboard counts Runs waiting for acceptance: undecided runs with something recorded whose operator is someone else, with the oldest set up. |

This feature leaves out multi-rule control statistics and charts, and reagent lots. An order on an
accepted run stays on it, so a result repeated after review is changed on the order.

### Result file import with saved mappings

A supervisor saves a [mapping](workflows.md#import-a-result-file) for each test, and staff import an
instrument's CSV, tab-separated or Excel file onto a run. Each row names a specimen or a well on the
run. Values go through normal result entry as first results.

| Feature | How it works |
| --- | --- |
| Saved mapping per test | The separator and decimal mark of a text file, the row naming the columns, the column naming the specimen or well, and a long layout (a column names the line) or a wide one (a column per line). Each line read has its name in the file. A change saves the next version with a reason. |
| Preview, then import | The preview shows what each row will set or why it is refused: no such well or specimen, a control, an unknown line, a line already entered, the wrong decimal mark, or a value result entry refuses. The import saves those values, or nothing if anything changed since. |
| Where a result came from | The original file is kept with its SHA-256 and the mapping version that read it. Each imported result shows the file and row on the order until it is changed by hand. |

This feature leaves out control values from the file, vendor presets and instrument protocols
([Delimited file channel from the Interface Engine](#delimited-file-channel-from-the-interface-engine)).

### Delimited file channel from the Interface Engine

OpenBGA Interface Engine receives an analyzer's results over ASTM, AU or HL7 v2 and writes them as
a delimited file. Staff [import the file](interface-engine.md) onto the run with the test's saved
mapping.

| Feature | How it works |
| --- | --- |
| Channel settings | The guide lists the engine's file settings that the import can read: the separator, UTF-8, a header row, quoting and file names that do not append to an earlier file. It explains each one. |
| Tested example | A chemistry analyzer's ASTM results, written by the engine as a comma-separated file with one row per result. The engine's simulator checks every byte of the file, and the import tests and a browser journey read it with the documented mapping. |
| One specimen per file | With `require_single_group: true`, as the guide sets it, the engine refuses a batch of several specimens instead of writing every row under the first specimen's number. |

This feature leaves out a listener for instrument protocols inside the LIMS, collecting files from
the engine's folder, and orders sent to analyzers.

### Cultures and isolates

Staff can [record a supplied finding](workflows.md#record-a-supplied-finding) of **Growth** or
**No growth**. Each reported amount and identification belongs to an existing numbered isolate
record under the ordered specimen. The laboratory supplies both lists of terms. The LIMS keeps
the earlier wording, who changed it, when and why.

A reviewed finding can appear on a preliminary report with **Identification pending**.
A later identification on a released result goes through amendment and independent review.
The earlier version remains available. This feature records findings supplied to the laboratory.
It provides no identification methods, instrument imports or default organism list.

### Antimicrobial susceptibility

Staff can [record a susceptibility](workflows.md#record-a-susceptibility) on an order for a culture
isolate: an MIC or zone diameter per drug of the panel, with any qualifier as reported. Each value
is interpreted when saved as susceptible, intermediate, susceptible-dose dependent, resistant or
none, from the breakpoint a supervisor entered for the species, the isolate's organism group, the
drug and the body site, with its document and edition. The result keeps a copy of the breakpoint
used, and the report prints a table per isolate.

| Feature | How it works |
| --- | --- |
| Breakpoint table | Supervisors add rows by measure, species, organism group, drug and optional body site (the received specimen's type), with the susceptible and resistant limits, the category between them, and the document and edition. A row never changes: it is ended with a reason and another added. The product ships none: CLSI VET01S, 7th edition (2024), is licensed. |
| Organism groups | Each group lists the identifications it covers, from the laboratory's identification lists. The isolate's identification comes from its culture finding. |
| Interpretation | A row for the isolate's body site is used before one for every site. No row, two equal rows, no single identification or a qualified value that spans categories gives no interpretation, with the reason. |
| Corrections and reports | Saving again with a reason works every interpretation again from the table then in use. A released result is corrected by amendment. The PDF, JSON (`vl.report-data/8`) and CSV carry each drug's value, interpretation and breakpoint. |

This feature leaves out shipped breakpoints, stewardship tiers or drug suppression rules, and
instrument files.

### Narrative pathology reports and pathologist sign-out

Staff can [record a narrative result](workflows.md#record-and-sign-out-a-narrative) and choose
**Full report** or **Diagnosis only**. The second choice keeps the descriptions and narrative
comment off every client copy. Pathologists can insert text from their own saved snippets.

An independent pathologist with **Can review and release results** enters their password again
to approve the whole order. The report shows the signer and time. A corrected result requires
a new sign-out. Earlier copies keep the wording originally released.

### Images on results and reports

Staff can [attach files to an order](workflows.md#choose-images-for-a-report), caption each
image and choose which pictures to include. An independent reviewer checks the copies and
captions before release. The laboratory keeps the inspected originals and their checksums.
Other files and unselected pictures stay with staff. Earlier reports keep the pictures
approved for that version.

### Necropsy cases

Staff can [record supplied gross findings](workflows.md#record-a-necropsy-case) on an existing
order and release them after independent sign-out. The case links existing records for the same
animal under the same accession. A final report includes the reviewed results and a summary
signed by an independent pathologist. Staff retain a dated disposition and its history privately.
Fees and forensic procedures are outside this feature.

### Independent review and reports

In the [public demo](https://openbga-veterinary-lims.onrender.com/), sign in as
`demo_client` and search Reports for `CAH-8904`. The preliminary PDF shows the reviewed serum
results and lists the second test as pending. The final PDF includes both tests. The practice
can still open the preliminary version and see which report replaced it.

To compare a correction with the original, sign in as `demo_client_farm` and find `DF-0912`.
The amended report corrects the farm’s reference and a note. It stays preliminary while another
test is pending.

| Feature | How it works |
| --- | --- |
| Staff authorization by section and test | Supervisors and administrators [record a person's authority](workflows.md#staff-authorizations) to enter results, review them or both. Official tests also require a current personal certification. The Technologist dashboard puts authorized work first. The Laboratory supervisor dashboard links to grants and certifications ending within the notice period, initially 30 days. |
| Independent review of results | A staff member with **Can review and release results** checks the values, flags, intervals, comments and history. Anyone who entered or changed a value on the order cannot review it. Acceptance locks the results. A return sends them back with a reason. The review queue puts STAT orders first. The lab keeps a record of who reviewed each order and when. |
| Earlier results for an animal | Find the animal's accessions and filter released values by component. At entry and review, [compare up to three earlier results](workflows.md#compare-earlier-results) from this laboratory for the same submitter and site. Staff can include them in a report that has no additional recipients. |
| Reportable conditions and notification records | Supervisors and administrators publish the laboratory's own list with its source, authority, category, version, target and exact test values. Each accepted review records matches. Both dashboards link to [pending and overdue matches](workflows.md#record-a-notification), with the oldest review. Staff in these two roles can document, correct or withdraw a record of a notification already made. The application sends nothing. |
| Release preliminary and final reports | An authorized reviewer can [release a preliminary report](workflows.md#release-a-report) with reviewed results while a test, specimen decision or identification is pending. Final release requires a decision on every specimen, review or cancellation of every order and no pending identification. Each version has its own number, such as `26-000123-R1`, and names the versions it replaces. The lab keeps the exact PDF and data with their checksums. The report identifies the animals, specimens, deviations, tests, reviewers and person who released it. These records support AAVLD Requirements 2018-07 §5.10.8 and ISO/IEC 17025:2017 §7.8.2.1. |
| Amended reports | A supervisor records a reason and selects the released results to correct. The supervisor can also correct details of the accession or its animals without changing the animal’s own record. Each affected order needs a fresh review by someone who never entered or corrected a result on it. The lab keeps the original values, dates and staff names. The new PDF names the report it amends and explains what changed and why. Staff and authorized clients can still open earlier versions within their access. These records support ISO/IEC 17025:2017 §§7.5.2 and 7.8.8.2, as quoted in the FDA and Vet-LIRN white paper (2022), and AAVLD Requirements 2018-07 §5.10.9. |

### Holds on results and affected reports

Supervisors can [hold results](workflows.md#hold-results-and-find-affected-reports) on selected
orders, every order of a test or the orders on one run. A hold blocks review and release during its
dates. The supervisor dashboard shows how many holds are in force and the number of orders they
cover. Supervisors can trace earlier reports by test, run and release date, including the
additional recipients recorded with each version. The laboratory keeps its nonconformance and
corrective action records separately.

### Report recipients and the delivery record

Client services, supervisors and administrators can [name additional recipients](workflows.md#report-recipients-and-delivery)
for future versions of an accession’s report. Each release keeps the organization, optional site
and contact, and delivery method. Portal accounts can open only the versions shared with them.
Revoking a recipient ends that access immediately. Adding the recipient again starts with the
next release.

Staff send mail and fax outside the application and record who sent each copy and when.
**Mail and fax not recorded** on the Client services dashboard counts versions with a copy
still waiting, shows the oldest release and opens the same list.

### Price lists and charges on accessions

Billing staff and administrators [publish dated lists](workflows.md#price-lists-and-charges)
of test and panel prices, optional accession and STAT fees and named fees. New orders keep the
price in effect on the laboratory day of placement and the bill-to organization. Billing can
resolve missing prices without delaying work. Each panel has one charge. Manual charges and
credits need a reason. A final report makes priced lines for the work it covers ready to invoice.

### Invoices

Billing staff and administrators [preview an invoice](workflows.md#invoices-and-credit-notes)
for one bill-to organization over the dates its charges became ready. Issue keeps the number
(`INV-000123`), parties, amounts and PDF. Staff can credit all or part of an original line
with a reason. Each credit note has its own number and PDF. The invoice stays unchanged.

### Billing dashboard

Billing staff can [open the records that need attention](workflows.md#the-dashboard) from their
dashboard. It shows ready, unissued charges with their signed total, number of payers and oldest day
ready. It also shows accessions first finalized since the first price list took effect that have no
noncredit charge, and ready charges whose payer is inactive or lacks an active Billing contact.
Counts and signed amounts for invoices and credit notes cover this month to date and the previous
calendar month. Each count opens its filtered list.

### Invoices in the client portal

Portal accounts with whole-organization access linked to an active Billing contact can
[download the invoices and credit notes](workflows.md#download-invoices-and-credit-notes)
issued to their organization as payer. **New invoices** on Home opens the documents this
account has yet to download, regardless of age. Each download leaves an access record.

### Accounting export of issued invoices

Billing staff and administrators can [download the accounting CSV](workflows.md#accounting-export)
for an inclusive period of laboratory issue dates. It has one row per issued invoice or credit
note line, with the payer and source references as issued, the currency and the signed amount.
The download leaves an audit record.

### Client portal and dashboards

When a practice checks the portal, it can see which submissions are still at the laboratory.
On the lab side, a supervisor can compare monthly rejection rates and follow a
[dashboard](workflows.md#the-dashboard) link to the records behind the figures.

| Feature | How it works |
| --- | --- |
| Submission requests from the portal | Clients list animals and specimens, choose tests and panels offered for each species and specimen type and print a requisition. The QR code carries only the request number. Client services compares the original with what arrived, records differences with a reason and opens one accession. Counts on both home pages open the requests waiting for receipt. |
| Reports in the client portal | The Reports page lists submissions from the client’s organization, restricted to the submitting sites its account can access. Rows show the number, client reference, animals, date received and status. They stack on a phone. During a correction, the latest release stays visible until the amendment is released. Pending work keeps the status Preliminary. A complete report gives the accession status Final, or Amended for a correction. Clients can download the PDF, JSON or results CSV for current and replaced versions. Each download leaves an access record. An additional portal recipient sees only its shared versions. Records outside the account’s access appear missing. |
| Machine-readable copy of each report version | Staff and authorized clients can download a JSON copy and a results CSV for any released version, including replaced versions. Each file uses the same frozen copy as the PDF. The CSV has one row per reviewed result line. [Report data format](report-data-v1.md) |
| Export outbox and resend | Administrators can [enable local handoffs](workflows.md#manage-local-report-exports) for future releases. Each enabled target keeps the report JSON and the test and component code maps as they stood at release. Scheduled jobs make the files available for local download and retry failed handoffs. Administrators can check each dispatch and resend the original files with a reason. |
| Report-ready email notices | Each preliminary, final or amended report records one notice per address for portal accounts with access, including additional recipients, and the submitter’s active Results and reports contacts serving the whole organization or the submitting site. The email gives the laboratory, accession number and a portal link. The submitter’s email can include the client reference. A notice for an additional recipient omits it, even when the address also serves the submitter. For a correction it says the report was amended. The email omits the reason, results, animal and owner names and PDF. Portal accounts can turn notices off in Preferences. The Scheduled jobs page shows failures and lists demonstration notices as Not sent |
| Client portal home with work and reports | Select either count to see the corresponding submissions. **New reports** counts current versions released in the last 30 days that this account has yet to download in any format, including amendments. **At the laboratory** counts Received, In progress and Preliminary submissions and shows the preliminary count and oldest receipt date. It excludes Cancelled, Final and Amended submissions. An account without access sees a message in place of the counts. The home page omits animal names, owner names and results. |
| Laboratory supervisor dashboard | Supervisors see the sections they lead, including orders placed outside the catalog's rule. Those who lead none see every section. Check specimens still awaiting a decision since before today and deviations without client consultation. This month's rejection and deviation shares link to Laboratory indicators. |
| Monthly laboratory indicators | Supervisors and administrators can [compare workload, receipt outcomes, turnaround by section and amended reports](workflows.md#monthly-laboratory-indicators) across twelve full months and this month to date. Each table and chart uses the same figures. Open any count for its records. The scheduled jobs preserve each closed month. A recount requires a reason and keeps the earlier figures. The lab sets its own goals. These records support ASVCP Guidelines 3.0 (2019), Sections 2 and 12, Table 2 in each, AAVLD Requirements (2018-07) §4.12.2 and ISO/IEC 17025:2017 §8.9.2 as reproduced in the FDA and Vet-LIRN white paper (2022). |
| Dashboards by role | Staff with several roles can switch dashboards. Client services can find accessions received today, accessions missing specimens, pending receipt decisions, deviations without client consultation and organizations without active contacts. The records support AAVLD Requirements (2018-07) §5.8.3 and §5.8.4 and ISO/IEC 17025:2017 §7.4.3. |
| Bench dashboard for technologists | Technologists see open orders by section, with STAT work first and the oldest waiting time. Open a queue for urgent, overdue or due-today orders. A retired section stays visible until its orders are complete. |
| Administrator dashboard | Check when scheduled jobs last ran successfully, see failed and pending email notices, and open the current announcements. |

### Pathologist dashboard

Pathologists can open their assigned cases, unassigned work and cases waiting on another section.
Each count opens the worklist with its filters applied. **Your cases** gives the oldest receipt
and the STAT, Overdue and Due today parts. **Your cases waiting on other sections** includes the
part with only one other-section order still open. **Waiting for your review** appears for holders
of **Can review and release results**.

A supervisor assigns a narrative or necropsy order, or a pathologist takes an unassigned case.
The history keeps who made each assignment and when, with a reason for changes. An optional
laboratory deadline shows necropsies with gross findings recorded and no report released on the
accession after the configured hours. Cancelled work stays out of these queues.

In the [public demo](https://openbga-veterinary-lims.onrender.com/), sign in as `demo_pathologist`
to find an assigned necropsy case waiting on another section and an unassigned narrative order.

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
| Assistant access (MCP), connections | Off until an administrator turns it on and names the staff roles, portal accounts and assistants allowed. A person [connects an AI assistant](assistant-access.md) that then acts as them, after confirming it is them. Each call rechecks the person. Each person ends their own connections; administrators end any with a reason and list and export every approval and call, without the content of what was asked or answered. |
| Assistant access (MCP), look-ups | The administrator switches on [groups of look-ups](assistant-access.md#what-an-assistant-can-look-up): accessions and specimens, animals, orders and worklists, results and reports, the catalog and client organizations. Portal accounts list the submissions and released report versions their portal shows. Each look-up applies the rules of the page that shows the same record; one the person may not open answers as not found. Pages hold at most 50 rows in a stated order, with each record's address. Every field is declared with a class: record facts, and owner and submitter details, premises identifiers and text people wrote, each off at the start. The settings page lists the fields each look-up returns, and the activity record keeps the record opened or the row count and the classes, never the search or the answer. Animal records are not human patient records (45 CFR §160.103). |
| Laboratory profile | Administrators manage the laboratory's name, address, contacts, logo, certificates and retention statement. |
| Application shell | Use a phone or desktop in light or dark mode. Staff can filter lists and save layouts and page sizes. |
| Platform | Page help, announcements and What's new are available in the application. Attachments undergo inspection and get checksums. Scheduled jobs retry queued email. The demo resets with invented records. |
| Accessibility review | Browser checks cover every page with Help. The [accessibility statement](https://openbga.github.io/veterinary-lims/accessibility.html) lists the keyboard journeys, the labels inspected and the limits of the review. |
| Release checks | Pull requests into `main` get application and migration checks. Pushes to `main` get a container test, and pushes to `develop` the same test with the demonstration reset before the public demo deploys. Developers run unit and browser tests locally or on GitHub. Security checks run weekly and on relevant changes. |

### Language choice and right-to-left layout

The first part of [Multiple languages](#multiple-languages). Each person
[chooses a language](workflows.md#choose-your-language) for their own interface from the account
menu. The application stays in English until they do.

| Feature | How it works |
| --- | --- |
| Ten languages | English, Simplified Chinese, Hindi, Spanish, Standard Arabic, French, Bengali, Portuguese, Indonesian and Urdu, each named in its own language. The choice is kept with the person's account, so it follows them to any workstation and never to the next person on a shared one. |
| What is translated | The top bar, the navigation menu, the account and theme menus, the Help panel's controls, the shared parts of forms and notices, what date fields, choice and file pickers and search boxes say (the calendar with its months and weekdays, the message under a date that cannot be read, the search in a long list, the clear buttons, the file types accepted and the file chosen, and for attachments the limits and why a file cannot be sent), the dialog a form opens in with its question about unsaved changes, the word "Error:" before a field's message, the warning before an automatic sign-out, the notice when what someone was typing comes back after one, the notices when a request fails or a display setting is not saved, what a screen reader hears while a form is sent, the error pages (a page that is missing or not theirs to open, a form that could not be verified, a server error), and the Language page, with the standard messages of the frameworks underneath (a required field, the admin console). Change password, the password reset pages for someone signed in, Email addresses, Two-factor authentication with its pages, Confirm access and Sign out. Where you are signed in and Sign-in history, with each entry's event and details. Single sign-on, with what it asks to confirm it is the person and what the provider's answer tells someone signed in. The two pages a sign-in can be held at, Choose a new password and Set up a second sign-in factor, and the password rule wherever a new password is chosen. Connect an assistant, with the look-ups and classes of fields it offers, Assistant connections, and for administrators All assistant connections and End connection. The staff Dashboard of every role, with its figures, panels and Queue definitions; the names of the roles stay in English. The Accessions list, with its columns, filters, statuses, purposes and what it says when it is empty; an accession's own page is still in English. The Specimens list, with its columns, filters, receipt decisions and what it says when it is empty, and a specimen's own page, received, derived or pooled, with its orders, its lineage, its history and what it confirms after a save, with the forms that record, decide and correct a received specimen, those that record and correct a derived one or a pool, and Receipt decisions at the bench; names, codes, specimen types, tests and every text staff write stay as entered, and the forms that order tests are still in English. Worklists and each section's worklist, with its columns, filters, priorities, statuses and what it says when it is empty; an order's own page and Enter results are still in English. Turnaround, with its columns, filters, due dates and targets, and Monthly turnaround; Turnaround settings is still in English. Pathology cases, with its columns, filters, statuses, due dates, the sex, age and kind of group under each accession number and what it says when it is empty; a case's own page, Take case and Preliminary report deadline are still in English. Review results, with its columns, filters, notes on orders someone else reviews, what it says when it is empty and what it confirms after a decision; an order's review page is still in English. Returned results, with its columns, filters and what it says when it is empty; the reviewer's reason stays as written, and an order's results page is still in English. Result entry with each section's list, with its counts, columns, filters, due dates, the lines entered, the sex, age and kind of group under each subject, each row's next step and what it says when it is empty; Enter results and Mark complete are still in English. Critical results without a call, with its columns, which limit was crossed, and what it says when it is empty; an accession's Call log and Record call are still in English. Client organizations, with its columns, filters, types, statuses and what it says when it is empty, and an organization's own page with its animals, groups, sites, contacts, portal accounts and History and what it confirms after a save; names, codes, addresses, notes, species and breeds stay as entered. An organization's timeline, with its filters, what each entry says happened and what it says when it is empty; the reasons people typed stay as entered. The forms that add or change an organization, a site and a contact and the one that sets a portal account's access, with their help, choices, notices and History and what they say when one cannot be saved; a role chosen from the list is shown in the reader's language, and one the laboratory typed stays as typed. The form that adds or changes a group, with its help, kinds of group, the notice that its name is already taken at the premises and what it says when a group cannot be saved, and a group's own page with its notices, its History and what it confirms after a save; names, codes, numbers, species, production classes and reasons stay as entered, and the Groups list is still in English. The forms that add or change an animal and its identifiers, with their help, choices, the age and the digits they read back as you type, the comparison with animals that may be the same one, an identifier's History and what they say when nothing can be saved, and an animal's own page with its facts, notices, identifiers, External identifiers panel, Accessions and earlier results, its History and what it confirms after a save; names, numbers, identifiers, species, breeds, markings, released results and reasons stay as entered, and the Animals list and the new animals of Receive accession are still in English. An external identifier's own page, with its facts, notices and History, and the forms that add, correct and end one, with their help, the systems offered and what they say when an identifier cannot be saved, on an accession, an animal or a specimen; identifiers, numbers, systems, schemes, names and reasons stay as entered, what an accession's or a specimen's page confirms after a save is in English like that page. Find by identifier, with its columns, filters, kinds of record and statuses, and the External systems list, a system's own page, with its facts, the count of its current numbers and History, and the forms that add or change a system, with their help and what they say when a system cannot be saved, are in each person's language too; codes, names, schemes, numbers and reasons stay as entered. The Species list, with its columns, filters, groups and statuses, a species' own page, with its facts, the tests offered and how many of their lines have an interval, its breeds and History, and the forms that add or change a species or a breed, with their help and what they say when a change cannot be saved; names, codes, tests and reasons stay as entered. Submission requests, with its columns, filters, statuses and what it says when it is empty, and a request's staff page, with what arrived, its History and the differences found at receipt, which the receipt keeps in English; Receive request is still in English. Report deliveries, with its columns, filter, kinds of report, the sex, age and kind of group under each report number and what it says when it is empty; names, species and breeds stay as released, and a version's own page, Report recipients and Record delivery are still in English. Send-outs, with its columns, filters, stages, due dates, the sex, age and kind of group under each accession number and what it says when it is empty; an order's own page is still in English. An order's referral, with its facts, stage, notices, returned report and History and what it confirms after a save, and the forms that refer an order, record its shipment and its report, correct them and withdraw a report, with their help and what they say when one cannot be saved or a file is refused; tests, laboratories, codes, numbers, file names and reasons stay as entered. Referral laboratories, with its columns, filter, statuses and what it says when it is empty, and a laboratory's own page with its History and what it confirms after a laboratory is saved; names, codes and reasons stay as entered. The form that adds or changes a laboratory, with its help and what it says when a laboratory cannot be saved. Holds, with its columns, filter, statuses, what each hold applies to, the number of orders on hold and what it says when it is empty, and a hold's own page with the orders it covers, its History and what it confirms after a hold is created or lifted; tests, specimens, reasons and external references stay as entered. The forms that place and lift a hold, with their help, choices and what they say when a hold cannot be saved. Affected reports, with its columns, filters, kinds of report and what it says when it is empty, and the recipients of each version it opens, with how and when each copy was sent; names, sites and destinations stay as recorded. Runs, with its columns, filters, decisions and what it says when it is empty; tests, instruments and names stay as recorded; and a run's own page with its controls and their values, lines to enter, plate, positions, result files, holds, what was removed and History and what it confirms after a change; instruments, controls, values, units and reasons stay as recorded. The forms that set up a run, add orders or a control to it, take one off it, enter its results by line, record its control values and accept or reject it, with their help, choices and what they say when a change cannot be saved; the run sheet is still in English. Control materials, with its columns, filters, ranges, statuses, what it says when it is empty and what it confirms after a material is saved; names, codes, values and units stay as recorded. The forms that add and change a material, with their help and what they say when a material cannot be saved. The order and filters of the History panel on every record page; its entries are in English on a page that is. The shared parts of lists: search and filters, their chips, empty states, the row count, pages and the Columns dialog. The line at the foot of a record page that says when and by whom it was viewed. In the client portal, the home page with its work, request and invoice panels, Requests with each request's page and New request, Reports with each submission's page, Invoices and Preferences. The rest of each page, page help, laboratory announcements and records stay as they are. |
| Email notices | The email that a report is ready or amended, and the notices about changes to how an account signs in, are worded in the language of the account they go to, as it stands when the email is sent. A Results and reports contact, who has no account, and an account that has not chosen get English. The laboratory's name, accession numbers, references, usernames, times and links stay as recorded, and the sign-in page's labels a notice quotes stay in English like that page. The sign-in code, the password reset link and the confirmation of an address added on the email page, which django-allauth sends, follow the same rule: in the language of the account they go to, although a code and a reset link are asked for from the English sign-in pages. The reply to an address that has no account is English. |
| Right to left | In Arabic and Urdu the page mirrors: the navigation menu moves to the right and arrows point the other way. Identifiers keep the order they were entered in: a microchip, an accession, specimen or report number, and what is typed in a field, read as they do on the tube, the label and the report. Text that is still English keeps its order too: a result such as `<10 U/L`, a reference interval, a credit, an age or an address reads as on an English page. |

This feature leaves out the browser's language, a laboratory-wide default, page help, other
pages' content, reports and the requisition a portal request prints.

## Next

No features are currently listed under Next. See [Later](#later) for longer-term plans.

## Later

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
  The choice of language, the right-to-left layout, the translated frame with the form dialog, the warning before an automatic sign-out, the notices about failed requests, what date fields, choice and file pickers and search boxes say, the error pages, the client portal's
  home, Requests, Reports, Invoices and Preferences pages, Where you are signed in, Sign-in
  history, Single sign-on, Change password, the password reset pages for someone signed in, Email addresses, Two-factor authentication, Confirm access, Sign out, Choose a new password, Set up a second sign-in factor, the password rule, the pages where an assistant is connected, listed and ended, the staff Dashboard, the Accessions list, the Specimens list with a specimen's page, the forms of received, derived and pooled specimens and Receipt decisions, Worklists and section worklists, Turnaround and Monthly turnaround, Pathology cases, Review results, Result entry with each section's list, Returned results, Critical results without a call, Client organizations with an organization's page, timeline and form and the forms of its sites, contacts, portal access, groups, animals and animals' identifiers, a group's page, an animal's page, an external identifier's page and forms, Find by identifier and the External systems list with a system's page and form, the Species list with a species' page and the forms of species and breeds, Submission requests with a request's page, Report deliveries, Send-outs with an order's referral and its forms, Referral laboratories with a laboratory's page and form, Holds with a hold's page and forms, Affected reports with a version's recipients, Runs with a run's page and forms, Control materials with their forms, the order and filters of a record's History, the email notices and the sign-in and password reset emails are [built](#language-choice-and-right-to-left-layout); other page content, page help and reports
  are in English today.
- **Basis:** Ethnologue 200, 2026 edition.
- **Depends on:** Language choice and right-to-left layout.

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
| Payments, ledgers, statements and collections | These stay in the lab's accounting system. Billing staff and administrators can [export issued invoices and credit notes](#accounting-export-of-issued-invoices). |
| Document control, training records, internal audits and corrective action | OpenBGA Lab Ops keeps quality records for a laboratory |
| Studies under Good Laboratory Practice and controlled-substance records | Different records with their own rules; not asked for by evidence |
| AI features inside the application, where it would call a model to draft, interpret, sort or decide | Not asked for by evidence, and they add a data processor the laboratory did not choose. Assistant access is a different thing: the application calls no model, and the laboratory chooses which assistant, if any, may connect |
| Reviewing, releasing or signing out through an assistant | Review, release and sign-out are a person's acts in the application. No look-up reaches them |
| Several laboratories in one installation | One laboratory per installation |
| Hosting, backups, network controls and physical safeguards | They belong to whoever deploys. See [operations](operations.md) |

## Why this order

Labs can now release a report, correct it and keep the original available to the submitting
practice. The next step is to show how often reports need correction, alongside workload,
receipt decisions and turnaround times.

Each new dashboard count follows the work it measures. New workflows add counts to the
dashboards of the people responsible for them.

Later work includes more result types and instrument files.
Referral and billing precede requests from the client portal, which complete the first version.
The plan then covers staff authorization. Interfaces
depend on an export queue and, where specified, a partner laboratory.

Assistant access was added on 2026-12-09 ([open decision](#open-decisions) 12). People who use an AI
assistant for their work want it to look up an accession, a specimen or a result without copying
text by hand, and the Model Context Protocol is the common way an assistant connects to an
application. The server is part of the application, is off until the laboratory switches it on, and
acts as the signed-in person with that person's permissions. Its two items led Later ([open
decision](#open-decisions) 13). Connections and look-ups of what the person may already open are built. The laboratory decides which assistants connect and what they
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
| [FDA CVM Vet-LIRN and AAVLD white paper: Comparison of AAVLD Requirements 2021 and ISO/IEC 17025:2017](https://aavld.memberclicks.net/assets/1_Oasis2020/Accreditation/Accreditation_Explained/FDA%20White%20Paper._Accreditation%20of%20VetLIRN%20Laboratories_Comparison%20of%20AAVLD%20Requirements-2021%20and%20ISO%2017025-2017.pdf) (2022-08-15) | 2026-12-08, read again 2026-12-12 for §7.11.6 (calculations and data transfers), p. 39 | Reproduces ISO/IEC 17025:2017 clauses beside the AAVLD Requirements 2021. The licensed ISO text and the current AAVLD document were not read, so clause numbers can differ |
| [AAVLD Requirements for an Accredited Veterinary Medical Diagnostic Laboratory](https://www.aphis.usda.gov/animal_health/nahln/downloads/AAVLD%20Requirements%202018.pdf), AC-1, version 2018-07 | 2026-12-08, read again 2026-12-09, 2026-12-10, 2026-12-11 and 2026-12-12 | §5.10.8 to §5.10.10 (interim, final, supplementary and replacement reports); §4.12.2 (inputs to management review, among them changes in the volume and type of work, client feedback and complaints); §5.8.3 and §5.8.4 (departures recorded at receipt, the client consulted when a specimen's suitability is in doubt). A later version exists and was not readable |
| [ASVCP Guidelines: Principles of Quality Assurance and Standards for Veterinary Clinical Pathology, version 3.0](https://repository.up.ac.za/bitstream/handle/2263/76138/Arnold_ASVCP_2019.pdf) (2019), Vet Clin Pathol, doi 10.1111/vcp.12810 | 2026-12-09, read again 2026-12-11 | Section 2, Table 2: quality indicators with how often to monitor them (workload, suboptimal samples, turnaround and complaints at least monthly). Section 12, Table 2: post-analytical indicators, among them reports delivered outside the turnaround time and corrected or amended reports. Read in the University of Pretoria repository's copy; guidance, not a requirement |
| [USDA VS Form 10-11 and instructions, May 2023](https://www.reginfo.gov/public/do/DownloadDocument?objectID=132832501) and [US 9 CFR §71.22](https://www.ecfr.gov/current/title-9/chapter-I/subchapter-C/part-71/section-71.22) | 2026-12-12 | Administrative fields in the blank form include animal identity, markings, home premises and veterinarian accreditation. The federal text was checked through 2026-12-10. Each laboratory specifies its own edition, fields and time limit. The software does not complete government forms. |
| [US federal, 9 CFR §71.22](https://www.ecfr.gov/current/title-9/chapter-I/subchapter-C/part-71/section-71.22) | 2026-12-08, 2026-12-12 | eCFR current through 2026-12-10. Paragraph (f) refers to timelines set at approval. Paragraphs (c), (e) and (h) cover the quality system, training and proficiency, approval renewal and certified staff. |
| [9 CFR §54.11](https://www.law.cornell.edu/cfr/text/9/54.11) (scrapie) and [9 CFR §55.8](https://www.law.cornell.edu/cfr/text/9/55.8) (chronic wasting disease) | 2026-12-08 | Retention for approved laboratories: 1 year for all cases, 5 years for positives. Cornell LII's copy |
| [US federal, 9 CFR §147.52(f)(2)](https://www.ecfr.gov/current/title-9/chapter-I/subchapter-G/part-147/subpart-F/section-147.52#p-147.52(f)(2)) | 2026-12-08, 2026-12-12 | eCFR current through 2026-12-10. This program specifies a reporting period for particular confirmed cases. The application assumes no universal period or starting event. |
| [US federal, APHIS](https://www.aphis.usda.gov/livestock-poultry-disease/surveillance/reportable-diseases) and [88 FR 58524](https://www.govinfo.gov/content/pkg/FR-2023-08-28/html/2023-18379.htm) | 2026-12-08, 2026-12-12 | The APHIS page revised 2026-12-10 describes a proposed national list. No list is installed. |
| [Washington State, WAC 16-70-015](https://app.leg.wa.gov/wac/default.aspx?cite=16-70-015) | 2026-12-12 | Effective 2023-06-11. Timing depends on the circumstances. Each laboratory determines its own policy. |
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
| [45 CFR §160.103](https://www.law.cornell.edu/cfr/text/45/160.103), definitions (HIPAA) | 2026-12-08 | "Individual means the person who is the subject of protected health information." Cornell LII's copy |
| [Ethnologue 200](https://www.ethnologue.com/insights/ethnologue200/), 2026 edition | 2026-12-13 | Languages ranked by total speakers. The ten planned are its first ten |
| Published submission forms, user guides and fee lists of United States veterinary diagnostic laboratories | 2026-12-08 | Read for the fields a submission carries, receipt and rejection practice, report kinds and fees. Not named here, since this page describes no particular laboratory; the maintainers' research notes list them |
| For assistant access: the [Model Context Protocol specification](https://modelcontextprotocol.io/specification/2026-07-28), revision 2026-07-28, with its [changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) and [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) pages and its [security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices); [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html), [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414.html), [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html), [RFC 9207](https://www.rfc-editor.org/rfc/rfc9207.html) and the Internet-Drafts [draft-ietf-oauth-v2-1](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/) and [draft-ietf-oauth-client-id-metadata-document](https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/) | 2026-12-09 | A specification that changes: the revision before it, 2025-11-25, opened with a handshake and kept sessions. The RFCs were read as the specification cites them, not in full. Read the current revision again before building |
