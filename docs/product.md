# OpenBGA Veterinary LIMS product scope

OpenBGA Veterinary LIMS is a laboratory information management system for veterinary diagnostic
laboratories. Each installation serves one laboratory and its clients: veterinary practices,
producers, animal owners, agencies and the other organizations that send it specimens. Staff
receive submissions, record the animals and specimens, order tests from the laboratory's catalog,
enter results against reference intervals for the animal's species, review them independently and
release numbered report versions. Clients read their reports in a portal from a phone or desktop.

Today the application is the frame the laboratory work is built into: accounts and roles, client
organizations with their sites, contacts and portal accounts, audit and access records, page help,
announcements, What's new, scheduled jobs, attachments and a synthetic demonstration. Sections and
paragraphs marked **Planned** describe work in the [roadmap](roadmap.md), with the item that builds
it. Everything else on this page exists. See the [workflow guide](workflows.md) for how staff and
clients use it.

The [accessibility statement](https://openbga.github.io/veterinary-lims/accessibility.html)
describes keyboard checks, browser coverage and limitations. Staff and clients can also open
**Help** and look under **Accessibility**.

## Who it is for

Veterinary diagnostic laboratories of small and medium size:

- private and independent reference laboratories;
- university and state diagnostic laboratories, or single sections of them;
- specialty laboratories, such as pathology, endocrinology or microbiology services.

Their work ranges from single companion animals sent by practices to herd and flock testing for
producers and animal health programmes. The first version serves the companion, equine and
mixed-practice work of a private or specialty laboratory completely, and the livestock work of a
state or university laboratory up to messaging with federal and state systems, which comes later.

## Scope and non-goals

In scope: the client and its animals; the accession with its specimens; receipt, acceptance and
rejection; a test catalog by species; ordering; results by kind; independent review; versioned
reports and amendments; the client portal; notices; billing up to an issued invoice and its export;
reference data that depends on species; and the records a laboratory needs to show what was done,
by whom and when.

Not in scope:

| Left out | Why |
| --- | --- |
| Practice management and in-clinic analyzers | Practice software and analyzer vendors do this |
| Human patient testing | The product holds animal records only |
| Payments, ledgers and collections | They stay in the laboratory's accounting system |
| Document control, training, internal audits, corrective action | OpenBGA Lab Ops keeps a laboratory's quality records |
| Surveillance databases of animal health authorities | The laboratory exports to them |
| Several laboratories in one installation | One laboratory per installation |
| Any statement that a laboratory is accredited, compliant, approved or validated | The product records what people did; the laboratory answers for its own status |

## People and roles

Staff accounts hold one or more roles, checked on the server. A client portal account holds no
role. Superuser status alone grants no role.

Each staff role has its own dashboard, and a person with several roles chooses which to see. The
Client services dashboard counts receipt work, including requests waiting for receipt,
specimens not decided yet, accessions with no
specimen, organizations without a contact, deviations where the client is not recorded as
consulted, report versions with mail or fax still to record, and accessions received today. Each count opens its list with the same filters. The
Technologist dashboard has a row for each section with open orders, with its STAT, overdue
and due-today parts. Sections with work the person is authorized to enter come first.
Technologists also see how many specimens are due for disposal and the
earliest due date. The Pathologist dashboard shows assigned cases that still need sign-out,
unassigned cases and assigned cases waiting on another section. The laboratory can set a
deadline to flag necropsies whose recorded findings no released report includes. The Administrator
dashboard shows failed
scheduled jobs and email notices, the announcements showing now, and whether the scheduler runs.
The Laboratory supervisor dashboard shows the sections the person leads, specimens stuck at
receipt, holds in force with the number of orders affected, authorizations and certifications
ending soon, and this month's shares rejected and accepted with a deviation. Supervisors and
administrators can compare [monthly laboratory indicators](workflows.md#monthly-laboratory-indicators)
across the laboratory and follow each count to its records. A scheduled count preserves each
closed month. Counting it again requires a reason and keeps the earlier figures.
The Administrator and Laboratory supervisor dashboards both show **Matches without a
notification**, the overdue portion and the oldest matching review.
The Billing dashboard shows ready charges, final reports with no charges and ready charges
whose payer has no active Billing contact or is inactive. It also shows the count and signed
amount of invoices and credit notes for this month to date and the previous calendar month.

| Role | Work |
| --- | --- |
| Administrator | Laboratory settings, accounts and roles, security settings, assistant access, scheduled jobs, local report exports, announcements, the accession number prefix; also does the work of every other role |
| Laboratory supervisor | Keeps species and their breeds, sections, specimen types, units, the test catalog and its choice lists, panels, the code maps to external terminologies, reference intervals, the method register and the control materials of runs with their ranges. Approves independently authored methods. Records animals and groups; receives, corrects and cancels accessions; maintains retention classes, reviews specimen retention and corrects entries, records derived specimens, decides and corrects received specimens, corrects derived specimens and keeps the rejection reasons; orders tests and panels and cancels orders; enters results, marks orders complete, and opens and withdraws report amendments; manages report recipients and records manual deliveries; assigns pathology cases and configures their preliminary report deadline. Keeps reportable conditions and notification records. Checks and recounts monthly laboratory indicators. Places and lifts result holds and traces affected reports |
| Technologist | Records animals, their identifiers and groups; records specimens with their condition on arrival and decides them on receipt; records derived specimens, location references and past disposal events; orders tests and panels; reads section worklists; sets up runs, records control values and accepts or rejects runs operated by someone else; enters results, says a line was not done, writes the order's comment and marks orders complete |
| Pathologist | Approves independently authored methods. Takes unassigned narrative and necropsy orders, enters results, keeps personal snippets and marks orders complete. With the review capability, signs out independent pathology orders. |
| Client services | Keeps client organizations, sites, contacts and portal access, manages report recipients and records manual deliveries. Records animals, their identifiers and groups; receives, corrects and cancels accessions; records, decides, rejects and corrects received specimens; records and corrects derived specimens; orders tests and panels and cancels orders |
| Billing | Publishes price lists, checks charges, assigns missing prices, records manual charges and credits, and issues invoices and credit notes. |
| Client portal account | Submits requests, prints requisitions and reads its organization’s work and the report versions shared with it within its portal access. Linked Billing contacts with whole-organization access can download issued invoices and credit notes. |

## Capabilities

A capability is an explicit grant to a person or a group, effective only with a staff role. No role
implies one, and nobody holds one until it is given. A grant to a person can have a last day.

| Capability | Status | What it permits |
| --- | --- | --- |
| Can review and release results | Built | Accept or return complete orders of results others entered, and release report versions |

For entry and independent review, each person also needs a current [staff authorization](workflows.md#staff-authorizations)
for the test or its section when ordered. Official orders require the person's current proficiency
certification for that test as well. Supervisors and administrators record these grants with dates
and evidence references. The same checks apply to their own work. Report release keeps its
separate capability check.

## Client records

Staff keep each organization's name, kind, account number, address, contacts and sites. Kinds cover
a veterinary laboratory's clients: companion-animal, mixed or large-animal and equine practices,
specialty hospitals, producers, animal owners, agencies, shelters, zoos and wildlife organizations,
research institutions, referring laboratories and internal departments. A site is a clinic, a farm
or premises, an office, a facility or a collection site. A contact has responsibilities (ordering,
results and reports, billing, logistics, quality, technical, general) and can be linked to sites. A
contact and a sign-in account are separate records. Organizations, sites and contacts are
deactivated, never deleted, and each organization has a timeline of its changes.

The submitting veterinarian is a contact of the submitting organization, with a licence or
accreditation number given on the accession. A site of kind premises can carry a premises
identification number (seven letters and digits, checked with its check character) and a location
identifier, and an accession names the premises its specimens were collected at, a premises site of
the submitting or the owner organization; the report prints both numbers.

## Client portal rules

A portal account belongs to one organization. It is given access to the whole organization or to
listed sites, with an optional last day after which the access grants nothing. Client accounts have
no staff roles.

A portal account sees the accessions its organization submitted, narrowed to its sites (the site
each was submitted from) when its access is narrowed; an accession with no site needs access to the
whole organization. It sees only released report versions, never results that are not yet
released. A recipient from another organization sees only versions released to that recipient
for portal delivery. The organization must remain active. A named site must be active and within
the account’s access. With no named site, the account needs access to the whole organization.
A named contact must remain active, serve the selected site and be linked to the account.
Neither ownership nor billing grants access. Each download leaves an access record.

[Report recipients and the delivery record](roadmap.md#report-recipients-and-the-delivery-record)
also covers staff handling of mail and fax. A replacement or revocation requires a reason and
stops access and outstanding deliveries under that recipient. Other valid routes remain in force.
Adding the same recipient again authorizes only future releases.

A portal account with access in force may submit a request and print its original requisition.
An account limited to listed sites names one of them; only whole-organization access sends a
request without a site. After its last day or a reset the account sends no new requests, but it
can still read its own requests for its current organization. Other requests of that organization
need access to the whole organization or to the request's active site. Receiving a request opens
one accession. Access to that accession is checked separately.

A portal account with whole-organization access linked to an active contact there with Billing
responsibility can download [invoices and credit notes](roadmap.md#invoices-in-the-client-portal)
issued to its organization as payer. The organization must be active. A single PDF can cover
several sites. Listed-site access cannot open it. **New invoices** counts all issued copies
this account has yet to download.

## Entities and relationships

**Planned**, apart from the client records above, species and breeds, animals with their
identifiers, groups at client premises, the test catalog, accessions with their subjects, specimens and ordered tests, and
identifiers from other systems on accessions, animals and specimens.

```
Client organization --< Site, --< Contact, --< Portal account
Client organization --< Animal --< Animal identifier (scheme, value)
Client organization --< Group (herd, flock, pen, tank, lot) at a Site of kind premises
Accession >-- submitter (organization, site, veterinarian), owner or producer, bill-to
Accession --< Subject (an animal or a group, with species, breed, sex and age as at collection)
Subject --< Specimen --< derived Specimen (aliquot, block, slide, isolate, extract)
Specimen --< Ordered test >-- Test --< Component
Test --< Method --< Method evidence
Test revision >-- Method approved when the revision was made
Ordered test --< Result (one per component) --< Result revision
Component --< Reference interval (species, sex, age range, breed)
Accession --< Report --< Report version (preliminary, final, amended)
Accession --< Charge line --> Invoice
Accession, Animal or Specimen --< External identifier (system and scheme, value) >-- External system
```

| Entity | Fields that matter | Rules |
| --- | --- | --- |
| Species | Code, common name, scientific name, taxonomic group, whether neutered sex values apply | Built. A code never changes once saved; common names are unique among active species; retired, not deleted |
| Breed | Species, name, optional code | Built. Kept by the laboratory; names unique within the species; a code, once given, never changes; retired, not deleted |
| Animal | Number `AN-000123`, organization, name, species, breed, sex, date of birth or estimated age with the date given, colour and markings, owner's name as text, identifiers | Built. Number and organization never change; identifiers are (scheme, value) pairs stored exactly as written, an official animal identification number checked to be 15 digits and a microchip number 9 to 15 digits; a duplicate within the organization asks for confirmation; deactivated, never deleted |
| Group | Permanent number, name, client organization, premises, kind, species, production class, active status | Built. One species per group. The number and client stay fixed. A change requires a reason. |
| Accession | Number, submitting organization, site and veterinarian, owner or producer, bill-to, client reference, purpose of testing, collection date, received time, receiver and route, routine or STAT, clinical history, status | Built. A number is never reused; the number and the submitting organization never change; details are corrected with a reason; cancelled with a reason, never deleted |
| Subject | Accession, species and an animal, group or external pool. Animals have individual details. Groups have counts for the submission | Built. One group per accession, with its identity, premises and counts recorded for that submission. Individual animals keep their own details. A corrected collection date works each animal’s age again from the copied basis. |
| Pool | External identifier unique on the accession, one specimen and ordered member references | Built. Members identify eligible specimens of different animals of one species on the accession. The laboratory sets a member limit per test. The result belongs to the pool. |
| Specimen | Identifier, subject and specimen type. Receipt records hold containers, collection date, coolant, container problems and decision. Derived records hold the parent, kind and date made | Built. A derived specimen extends its parent's identifier, stays with its animal or group and can take its own tests. The source must be accepted, including acceptance with a deviation. Corrections require a reason |
| Section, specimen type, unit | Code; a section has a name and an optional lead supervisor; a specimen type a name, container or tube, coolant and whether it can be divided; a unit its printed symbol, an optional UCUM code and a description | Built. A code never changes once saved; names unique among active records; a unit's symbol stored exactly as written; retired, not deleted |
| Test and component | Test: code, name, section, species offered for (every species when none), specimen types accepted, turnaround target as text, note for submitters. Component: code, name, result kind (numeric, choice, text, titre), unit, decimal places and optional calculation for numeric, choice list for choice, dilution series and optional species cutoffs for titre, print order. Choice list: code, name and values with a label, order and whether the value is an abnormal finding | Built. Each saved change kept as a numbered revision that never changes; an order will keep the revision in force, and results what they were entered against. A component's code, kind and list never change; retired, not deleted |
| Method | Test, version, name, document reference, status, evidence and files, approval date and approver, retirement date and reason, corrections | Built. A supervisor or pathologist independent of the authors approves a method with current evidence. A test has at most one approved method. Prior versions and reasons for corrections stay in the register. |
| Reference interval | Component, species, optional sex, age range and breed, low and high limits, unit, source, dates in use | The most specific match applies; equal matches are refused when saved |
| Code map | The laboratory's record by kind and local code (`DOG/BEAGLE`, `CBC/WBC`, `POS-NEG/POS`), the external code system, the code, display text, release, first day, an optional end and a note | Built. At most one map of a record and system in use on any day; ended, never deleted; an end given or moved is today or later and never removed, and a new map may have both days past; what it points at and its first day never change; corrections need a reason and apply to every day the map is in use. The product ships no codes of any external system |
| Official paperwork | Test revision, form number and edition, required fields, receipt window, individual animal, draw date, serial and recorded details | Built. The laboratory opts in per test. The receiver records a form for each animal and intended test. Each order keeps the form it used, even after a reasoned correction. Only its number, edition and serial are added to the report. |
| Ordered test | Specimen, test and the test revision ordered, priority, who asked, reason when ordered outside the catalog's rule, status, entrant, reviewer, cancellation reason | Built. Status: ordered, in progress, complete, reviewed, cancelled; ordering sets ordered, the first result in progress, the entrant's completion complete, the reviewer's acceptance reviewed (a return puts it back in progress), and cancelling cancelled, before any result. Each completion and each review keeps who and when. One order of a test per specimen that is not cancelled; never deleted |
| Turnaround | Working weekdays, named holidays, numeric business-day target per test code, first completion time | Built. All staff see overdue and due-today work by section. The monthly report groups orders by test and local month of receipt. Supervisors and administrators keep the calendar and targets with a history of changes. |
| Result | Ordered test, component, value as typed, qualifier, choice or text, titre reciprocal and interpretation, calculation and its input revisions, "not done" reason, interval applied with its limits and unit, flag | Built. One per component of the test revision ordered; every save kept as a numbered revision with who, when and, for a change, why; never deleted |
| Price list | Effective date, currency, test and panel prices, automatic and named fees | Built. Each publication is a complete revision. No prices are supplied at setup. |
| Charge | Accession, original payer, item, source price, amount, orders and covering final report | Built. Payer corrections, assigned prices, reversals and readiness keep the original line and their own history. |
| Invoice or credit note | Number, laboratory, payer, readiness period, charge lines, signed total, currency, issuer, issue time, PDF and checksum | Built. A credit note identifies its original invoice and lines and explains the correction. Issued documents never change. |
| Export dispatch | Released report version, local target and revision, message kind, files and checksums, status and attempts | Built. Administrators can enable local handoffs and request another copy with a reason. Each resend keeps the original files and adds its own history and receipt. |
| Report version | Number, kind, what it replaces, reason for an amendment, frozen content, PDF, checksum, released by and when | Built. The database keeps every released version unchanged, numbered without a gap; each order of the accession recorded as reported reviewed, pending or cancelled; each download recorded |
| External system and external identifier | System: code, name, scheme (which of its numbers), active. Identifier: system, the accession, animal or specimen it is on, value as written without surrounding spaces, when it ended and why | Built. A system's code never changes; retired, not deleted. An identifier is on exactly one record; among those not ended, one system gives a value (compared ignoring capitals and spaces) to one record of each kind; corrected or ended with a reason, never deleted. Distinct from the animal's own identifiers (tags, microchips) |

## Identifiers

The laboratory can use these identifiers today.

| Identifier | Form | Rule |
| --- | --- | --- |
| Accession number | `26-000123`: two-digit year, six-digit sequence starting again each year, optional prefix set by the administrator | Built. Given when the accession is received; never reused, a cancelled accession keeps it; the year is the year of receipt in the laboratory's time zone |
| Specimen identifier | `26-000123-1`; a derived specimen extends its parent, `26-000123-1.2` | Built: a received specimen takes the next place on the accession and a derived specimen the next place under its parent, never reused, also after a rejection or a cancellation, and printed on labels as text, Code 128 and QR code |
| Report version number | `26-000123-R1`, `26-000123-R2` | One sequence per accession across preliminary, final and amended versions |
| Animal number | `AN-000123` | Built. The laboratory's own, given when the animal is recorded and never reused; the animal's other identifiers sit beside it |
| Identifier from another system | As the other system writes it, without surrounding spaces, with that system and scheme | Built. Never parsed or reformatted; one record of each kind per system and value at a time; the laboratory's own numbers stay the records' identifiers |
| Invoice number | `INV-000123` | Given at issue, numbered consecutively |
| Credit note number | `CN-000123` | Given at issue in a separate sequence |

The format is an [open decision](roadmap.md#open-decisions) with this default.

## Species handling

**Built:** a laboratory supervisor keeps the laboratory's species on the Species page: a short code
that never changes once saved, a common name, an optional scientific name, a taxonomic group, and
whether the species uses the neutered sex values. Each species has its breeds, each with an optional
code. An animal's sex is one of male, female, castrated male, spayed female and unknown; a species
that does not use the neutered values offers only male, female and unknown. An age is given in days,
weeks, months or years, and compared in days (a month counted as 30.4375 days and a year as 365.25).
A retired species or breed stays on the records that use it and is not offered for new ones.
`setup_lab` loads a starter list of seventeen common species by name and never changes a species
that exists. Every staff role reads the Species page.

Species shapes each step from ordering to the report.

- Each subject on an accession carries a species. Individual animals keep their breed, sex and
  age at collection. External pool records have no individual reference interval or flag.
- A test is offered only for the species it names (all, when it names none) and for the specimen
  types it accepts. Ordering outside that needs a reason, which the order keeps.
- The reference interval applied to a numeric result is the most specific one for the subject's
  species, and where the laboratory has set them, sex, age range and breed. The interval is chosen
  when the value is saved and kept with the result, so a later change to the laboratory's intervals
  does not change a reported flag. The intervals themselves are built: the laboratory keeps them
  under **Reference data**, and **Which interval applies** shows the choice the results will make
  ([workflows](workflows.md#reference-intervals)).
- A titre uses the species recorded on the accession and the laboratory's cutoffs kept with the
  ordered test revision. A result with no rule for that species or an uncertain qualified value
  explains why there is no interpretation.
- Reports identify each subject and print breed, sex and age for individual animals.
- A susceptibility result is interpreted with the laboratory's breakpoint for the species on the
  accession, the isolate's organism group, the drug and the body site, and keeps a copy of it.

The product ships common species names. It ships no breed list, reference intervals, titre settings or breakpoints
([open decisions](roadmap.md#open-decisions) 2 and 7): the laboratory enters its own, or imports
them through [Catalog CSV files](workflows.md#catalog-csv-files).
The demonstration's intervals and titre settings are invented and marked as examples.

## Life cycle of an accession

The status follows the orders and released versions. While an amendment is open, the last
released version remains current.

| Status | Meaning |
| --- | --- |
| Received | The accession is open; specimens are being decided and tests ordered |
| In progress | At least one test has results |
| Preliminary | A report version is released and no final one covers the accession: the latest is preliminary, or a test was ordered after the final version and no version reports it yet |
| Final | The latest version is final (every order reviewed or cancelled, every specimen decided and no identification pending) and no test has been ordered since, or only ones cancelled since |
| Amended | The current version is an amendment and all work is reported. An amendment with pending work stays Preliminary |
| Cancelled | Cancelled with a reason before any version was released |

### Receipt and acceptance

Client services or a supervisor opens the accession when the submission arrives, and it takes its
number at once. The submitting organization and veterinarian, owner or producer, bill-to party,
client reference, purpose of testing, collection date, time received, who received it, the route and
the history are recorded, with the animals or group. Client services, a technologist or a supervisor records each
specimen of an animal or group, including its type, the number of containers, its collection date where it differs, the
coolant as found on arrival and any container problems (broken, leaked, unlabelled, wrong tube). Each
specimen is accepted, accepted with a deviation, or
rejected with a reason. A deviation is recorded with whether the client was consulted and asked for
testing to go ahead, and the report states which results it may affect. A rejected specimen takes no
tests and is listed on the report. A specimen may wait for its decision; until it is accepted it takes
no tests. Corrections after receipt need a reason and keep the first values.

### Ordering

Tests are ordered on accepted specimens from the catalog, as routine or STAT, recording who asked.
Each test needs an [approved method](workflows.md#test-methods), even with a species or specimen
type exception. A panel orders all its tests or none. Earlier orders keep their test revision
and its original method even after the method is retired.
An order is cancelled with a reason before it has results. Each
section has a worklist of its open orders. A run gathers open orders of one test for a set-up day on
an instrument, in numbered positions or plate wells with controls; an order is on one run at a time,
and its results are entered from the run through normal result entry or imported from the
instrument's file with the test's saved mapping, the original file kept. An analyzer that only
sends ASTM, AU or HL7 v2 reaches the import through a file written by OpenBGA Interface Engine
([guide](interface-engine.md)). A control naming one of
the laboratory's control materials takes values judged against the material's ranges. Someone
other than the operator accepts the run, after which its orders' results are reviewed, or rejects
it with a reason, which takes its orders off to be run again.

For an add-on, staff record who asked, how (telephone, email or portal message) and when. The
person placing the order confirms that enough specimen remains for all the tests requested.
These details stay on each order, including cancelled orders. Only staff can read them. Portal
accounts cannot submit requests here.

### Referral to another laboratory

A referral stays on the original order. Staff record the performing laboratory, shipping date,
tracking number and the other laboratory's accession number. Each received report is staff-only
evidence. Each result revision and review keeps its exact source. The released report names
the performing laboratory as recorded for that review, even after a rename or retirement.
Referral fees and electronic exchange are outside this workflow.

### Results by kind

| Kind | What is recorded | Item |
| --- | --- | --- |
| Numeric | Value as typed with an optional qualifier, unit, interval applied, low or high flag | Enter results with species reference intervals ([built](roadmap.md#built)) |
| Choice | A value from the component's list (for example positive, negative, suspect) | same |
| Text | Free text | same |
| Titre | Reported dilution with any `<` or `>`, exact reciprocal, species and interpretation from the ordered cutoffs | Titre results ([built](roadmap.md#built)) |
| Calculated | Sum, difference, product or ratio of two numbers on the same order, with the formula, input revisions and rounding rule | Calculated results ([built](roadmap.md#built)) |
| Culture | A supplied finding of Growth or No growth. Each listed reference keeps its number, reported amount and identification or pending label. | Cultures and isolates ([built](roadmap.md#cultures-and-isolates)) |
| Susceptibility | Per drug on an isolate: the MIC or zone diameter as typed with any qualifier, and the interpretation worked from the laboratory's breakpoint, kept with a copy of that breakpoint and its document and edition | Antimicrobial susceptibility ([built](roadmap.md#antimicrobial-susceptibility)) |
| Narrative | Gross and microscopic descriptions, diagnoses and comment. Choose a full report or diagnoses alone. | [Pathologist sign-out](roadmap.md#narrative-pathology-reports-and-pathologist-sign-out) (built) |
| Image | Attach images to an order, caption them and choose which copies to print. Originals stay with staff. | [Images on results and reports](roadmap.md#images-on-results-and-reports) (built) |

Staff can record a reason when a line they enter was not done. A calculated line waits for both
inputs and gives its own reason if it cannot produce a number. Every change keeps the earlier
value with who changed it, when and why.

### Critical results and the call log

The laboratory can set a critical low limit, a critical high limit or both on a numeric
reference interval. Each saved number keeps these limits alongside its ordinary flags. Staff can
see which current critical results still need a call recorded. The [accession call log](workflows.md#record-a-call)
keeps who gave which result revisions to whom, when, how and whether the recipient read them
back. It also covers results without a critical mark. A changed value needs its own record if
it is critical. Call details stay with staff. The laboratory decides when to call.

### Review and release

The entrant marks an order complete when every line has a value or "not done". A holder of Can
review and release results accepts it or returns it with a reason. Nobody reviews an order in which
they entered or changed a value or image. A reviewed order is locked. For a narrative order or a case with gross findings,
only a pathologist with that capability can approve the order. Sign-out asks for the password
again and serves as the review. An administrator can do a pathologist's work and still needs
the separate capability.

Staff can find an animal's accessions and released results on its record. At entry and review,
they can [compare earlier results](workflows.md#compare-earlier-results) for the same line,
animal, submitting organization and site. Only this laboratory's reviewed values on current
reports qualify. An open amendment removes the source accession from comparisons until release.

### Holds on results

Supervisors can withhold results on selected orders of one accession, on a test across
revisions, including later orders, or on a run. A run hold covers each order while it stays on the
run; an accepted run no longer changes. Both dates count in the laboratory’s time zone. A hold
prevents accepting or returning a result and releasing a version that includes that reviewed
result. Entry, corrections and access to earlier versions continue. Each placement and lift
keeps its own reason, time and author. An external reference can point to a record kept elsewhere.

Supervisors can find earlier versions by test, run and local release date. Each version shows the
original submitter, the additional recipients recorded at release and any recorded mail or fax.
Revocation leaves this history intact. A delivery instruction alone does not establish receipt.

### Reports and their versions

A report version is released by a holder of Can review and release results. A test, specimen
decision, identification or case summary still pending keeps it preliminary. Unreviewed tests appear without
values. A reviewed finding can show the supplied amount and **Identification pending**.
The final report names the preliminary versions it replaces. A version is a frozen copy of what
it reports, a PDF made from that copy and the PDF's checksum, and it never changes. The PDF identifies the laboratory, carries the report number on every page and marks the
end of the report. Tests added after a final version reopen the accession. For an add-on after
a final or complete amended report, the next release must be final and name the version it
replaces. Cancelling all the new orders restores the previous status. Staff release any open
amendment before placing an add-on and report or cancel new add-ons before opening an amendment.

Each preview starts without earlier results. The releaser may include up to three per reviewed
line if the version has no additional recipients. The PDF and the stored copy keep the selected
values and source report numbers even if the laboratory later corrects a source report.

Staff and clients with access to the report can download each released version as a PDF, a
JSON copy or a CSV of its reviewed results. Each download is recorded. Earlier versions
keep their own data files. When the PDF includes pictures, the JSON carries their
[captions](report-data-v5.md). The [results CSV](report-data-v1.md) keeps one row per reviewed line
and an extra row for each [signed case summary](report-data-v7.md) and each
[drug of a susceptibility](report-data-v8.md).

A laboratory can also keep a local export for each target an administrator enables. Each
release queues its JSON file with a separate copy of the test and component code maps for that
day. An administrator can download the files from a completed handoff. The outbox never
contacts another system. [Export outbox](workflows.md#manage-local-report-exports)

A necropsy case records supplied gross findings on one order. An independent pathologist
signs out the findings, which can appear on a preliminary report. A final report needs
an independent pathologist’s signed summary covering the current approved section results.
The laboratory keeps the dated disposition and its correction history private. The case
order is identified by the local specimen type code `BODY`.

### Amendments

A supervisor can open one amendment at a time on the latest preliminary or final version. The
reason appears on the report. The supervisor names the result lines or case summaries to correct or changes the report
details of the accession and its animals. A correction on an accession leaves the shared animal
record unchanged. The submitting organization and site stay fixed.

Selecting an input also selects every calculation that depends on it. Correcting the species
requires a fresh assessment of affected titres using the cutoffs saved with the order.
Each reopened order needs a correction and another independent review. The reviewer accepts
the specimen’s collection date and the animal’s species, breed, sex and age at collection.
Changing any of those facts requires a new review of each affected order. For example,
changing the collection date on a titre-only order requires a new review even if the titre
and its interpretation stay the same. The selected results get new revisions. Other results
and the order comment stay locked. Earlier values, completions and reviews remain attributable.
A correction to printed details alone can proceed straight to release when it leaves the
facts used in every review and result assessment unchanged.

The new version identifies the report it amends, the reason and what changed. The list of
changes includes every printed detail that differs from the amended version, including
corrections made since its release outside the amendment. The portal keeps showing the released
details until the new version is released. Staff and clients can still read the earlier versions
they have access to and download each one’s original PDF, JSON and results CSV.

A supervisor can withdraw an amendment opened in error, with a reason, before anything is
corrected under it: no detail correction at opening and no new revision of a selected result.
The released version stays current and unchanged, and no version is released. Each reopened
order returns to the review its released version reports, with the withdrawal and its reason in
the order's history. Releases and Correct details are available again, and another amendment
can be opened on the same version. Once something is corrected, the amendment is completed,
reviewed and released instead. The amendment keeps its opening record; the withdrawal is added
to it with who withdrew it, when and why.

## Reportable conditions and notification records

The laboratory supplies its own list. Supervisors and administrators publish each condition with
a local code, list version, source, category, authority and target time. Each condition refers to
one test line and exact values. Acceptance of an independent review records a match for each
applicable condition. A return records none. A changed policy applies only to future reviews.
Specimens marked as demonstrations can match only in the sealed demonstration.
Cancelling an accession takes its matches out of the queue and preserves their history.

Only these two roles can read the matches and document a notification already made. The record
names the authority, person reached, person who notified them, channel, time, case class and
follow-up. A separate account and timestamp identify the recorder. Corrections and withdrawals
keep their reasons and the earlier entries. Nothing is sent or added to a report. The elapsed
time since review is a local work measure. The laboratory decides what applies and when to act.

## Notifications

The outbox records security notices for account holders and report notices for clients.
Scheduled jobs retry failed deliveries. The demonstration and submissions with demonstration
specimens keep report emails off.

Each release records one notice per address for active portal accounts that can read that
version, including additional recipients, and the submitting organization’s active **Results
and reports** contacts with email.
A contact serves the whole organization or lists the active site the submission came from.
Portal accounts can turn off report emails in **Preferences**. That choice leaves contact and
security notices unchanged. Before each attempt, the laboratory checks that the original account
or contact still qualifies at the same address through an original delivery route.

The email gives the laboratory name, accession number and a link to the portal. A notice for
the submitter can include the client reference, sent as recorded, so staff keep personal
details out of it. A notice for an additional recipient leaves it out, even if the same
address also serves the submitter. For an amendment the message says the report was amended
and omits the reason. It adds no results, animal names, owner names or report attachment
([open decision](roadmap.md#open-decisions) 5).

Report and security notices, sign-in codes, password reset links and the confirmation of an added
email address are worded in the language the receiving account has
[chosen](workflows.md#choose-your-language), read when the email is sent. Contacts, who have no
account, and accounts that have not chosen receive English. The language of the person who
released the report or changed the account, or asked for the code or the link, does not affect
the email. The reply to an address that has no account is in English.

## Prices and charges

Among staff, only Billing and administrators see amounts. One published currency applies throughout
the laboratory. A zero price is explicit. A missing price waits for a decision and leaves
clinical work open. Referral and add-on orders use ordinary pricing. A final report, including
an amended final, makes each priced line ready once. Later work waits for its own final.
An [invoice](roadmap.md#invoices) gathers every unissued charge ready for its payer during
the chosen laboratory days. A payer correction affects only unissued work. A credit note can
reduce an issued line up to the remaining amount on that line and the invoice. The original
PDF stays available. Billing staff and administrators can [export issued documents](accounting-csv.md)
by laboratory issue date. Each row preserves the original payer and source references, currency
and signed line amount.

## Record keeping, audit and history

Every change is an audit event with the person, the time and the request identifier.
Assistant connections and every call an assistant makes are recorded by name and outcome (a
repeated refusal once a minute), with the record a look-up opened or the number of rows it
returned and the classes of fields returned, never with the content of what was asked or answered ([assistant access](assistant-access.md)).
Access records note what a person opened, never what was shown. Sign-offs keep exactly what was signed, with a
checksum. The laboratory states its retention policy on its profile; nothing is deleted by the
application.

Results keep each earlier value with its reason. Released report versions never change.
Catalog and code map imports keep a checksum and counts. The laboratory keeps its own files.

[Specimen retention](workflows.md#specimen-retention) keeps dated location references and
disposal entries for existing specimens, including derived ones. Each test uses its own
laboratory-defined class. A supervisor confirms which periods apply after final release.
The laboratory can define a longer period for an explicit positive classification. No periods
come with the application. Corrections preserve the prior record and the reason for the change.

On an accession marked as a legal case, the laboratory keeps a separate
[custody record](workflows.md#legal-cases-and-chain-of-custody) for staff who record specimens.
It keeps each transfer and signed correction, including the original parties, seal, transfer time,
signature and correction reason. Clients cannot see the designation or the custody record.
The designation sets no retention period and leaves report versions unchanged.

## Personal data

Animal records are not human patient records. The HIPAA Privacy Rule defines an individual as "the
person who is the subject of protected health information" (45 CFR §160.103, read 2026-12-08). State
laws on veterinary records and privacy differ, and whether one applies to a laboratory is the
laboratory's question. Owners, producers and submitting veterinarians are people: the product holds
the names and contact details the work needs, keeps them out of email notices, logs and audit
payloads, and holds an owner's name as text without an address where the client is a practice. The
demonstration, tests and screenshots use invented people, animals and results.

## Regulatory points that constrain design

These texts explain design decisions. They say nothing about what a particular laboratory must do,
and the product does not make a laboratory meet them. Read on the date given; the
[roadmap's sources](roadmap.md#sources) list addresses and editions.

| Point | Design consequence | Source, read |
| --- | --- | --- |
| Unambiguous identification of test items, kept when items are subdivided | Accession and specimen identifiers never reused; derived specimens extend their parent's | ISO/IEC 17025:2017 §7.4.2, in the FDA and Vet-LIRN white paper (2022), 2026-12-08 |
| Deviations on receipt recorded, the client consulted, a disclaimer on the report naming the results that may be affected | Specimen decisions with deviation text, consultation and a printed statement | ISO/IEC 17025:2017 §7.4.3 and AAVLD Requirements 2021 §5.8.3, §5.8.4, in the white paper, 2026-12-08 |
| Original and amended data kept, with the date, what changed and who | Result revisions and audited corrections | ISO/IEC 17025:2017 §7.5.2, in the white paper, 2026-12-08 |
| Report title, laboratory name and address, unique identification on each page, clear end | Report PDF content | ISO/IEC 17025:2017 §7.8.2.1 and AAVLD Requirements 2021 §5.10.2, in the white paper, 2026-12-08 |
| Interim reports uniquely identified and listing pending tests; the final report referencing the interim reports it replaces; supplements and new reports referencing the original | Preliminary, final and amended versions, each naming what it replaces | AAVLD Requirements, version 2018-07, §5.10.8 to §5.10.10, 2026-12-08 |
| Amendments to an issued report only as a further document identified as an amendment | Amended versions; released versions never change | ISO/IEC 17025:2017 §7.8.8.2, in the white paper, 2026-12-08 |
| Personnel authorized for reviewing and authorizing results | Current personal review grant, explicit capability and independent reviewer | ISO/IEC 17025:2017 §6.2.6, in the white paper, 2026-12-08 |
| The laboratory information system protected from unauthorized access, safeguarded against tampering and loss, failures recorded; validated by the laboratory before use | Roles, capabilities, audit, release notes and a visible version that support the laboratory's own validation | ISO/IEC 17025:2017 §7.11.2 and §7.11.3, in the white paper, 2026-12-08 |
| Results are messaged to the national network when "final and verified"; a patient may be one animal or a group; species coded with SNOMED CT | Review before release; groups as subjects; stable local codes, which the built code maps point at | NAHLN Quick User Guide; NAHLN HL7 Implementation Guide, Results, v5.0 (2020), 2026-12-08 |
| Official testing under a quality system acceptable to APHIS, by trained and proficiency-tested staff | The laboratory configures administrative paperwork on official tests. A personal certification is required for entry and review. | 9 CFR §71.22, 2026-12-08 |
| Reporting timelines set at approval | The laboratory enters its targets for notification records | US federal 9 CFR §71.22(f), 2026-12-12 |
| Programs and states use different reporting periods. The national list is a proposal. | Each laboratory keeps its own list, sources and targets | US federal 9 CFR §147.52(f)(2), APHIS proposal and Washington State WAC 16-70-015, 2026-12-12 |
| Animal identification number of 15 digits; premises identification number of seven characters with a check character | Format checks on those identifiers only | APHIS Official Animal Identification Device Standards v3.1 (2024), 2026-12-08 |
| Web content of state and local governments to WCAG 2.1 Level AA from April 26, 2027 or April 26, 2028 | WCAG 2.1 AA as the design target | 28 CFR §35.200, 2026-12-08 |

## Assumptions

Where research found no source, the product chooses the option that is cheapest to change later.

| Assumption | Default | What would change it |
| --- | --- | --- |
| Accession numbers by year and sequence suit most laboratories | `26-000123` with an optional prefix | A laboratory with an existing format to keep |
| Who releases routine numeric results | Any holder of Can review and release results who did not enter them | Laboratories asking for release by section heads only |
| Practices are the main portal users; owners rarely need portal access | Submitting organization only, others when named | Owners or producers asking to see reports directly |
| Billing ends at an issued invoice and its export | No payments | Laboratories asking to take payment |
| Small laboratories receive instrument results as files more than through protocols | File import with saved mappings; an analyzer that only speaks a protocol goes through a file written by OpenBGA Interface Engine | Laboratories asking for results to arrive from analyzers without a person importing each file |
| One species per group | Mixed groups refused | Wildlife or aquatic work needing mixed groups |
| Each person chooses their own interface language | English until a person chooses; the browser's language is not read and the laboratory sets no default | Laboratories asking that the browser's language apply, or for one language for everyone |

## First version

The first version requires all the items below.
Each requirement below is built by exactly one roadmap item.

| # | Requirement | Roadmap item |
| --- | --- | --- |
| 1 | Species with breeds, sex values and age units | Species, breeds and the animal's sex and age ([built](roadmap.md#built)) |
| 2 | Animals under a client with identifiers as scheme and value | Animals and their identifiers ([built](roadmap.md#built)) |
| 3 | Sections, specimen types and units with stable codes | Sections, specimen types and units ([built](roadmap.md#built)) |
| 4 | A test catalog by species with result components | Test catalog with result components ([built](roadmap.md#built)) |
| 5 | Reference intervals by species, sex, age and breed | Reference intervals by species, sex and age ([built](roadmap.md#built)) |
| 6 | An accession with submitter, owner, bill-to, purpose, receipt details and animals, numbered at once | [Receive an accession with its animals](roadmap.md#receive-an-accession-with-its-animals) |
| 7 | Specimen condition on receipt, deviations and rejection | Specimens, condition on receipt and rejection ([built](roadmap.md#built)) |
| 8 | Ordering by species and specimen type, STAT, cancellation and section worklists | Order tests on specimens ([built](roadmap.md#built)) |
| 9 | Numeric, choice and text results with the interval applied and kept | Enter results with species reference intervals ([built](roadmap.md#built)) |
| 10 | Independent review by an authorized person who did not enter the results | Independent review of results ([built](roadmap.md#built)) |
| 11 | Preliminary and final report versions, frozen, numbered, with a PDF and checksum | Release preliminary and final reports ([built](roadmap.md#built)) |
| 12 | Released reports in the client portal, scoped to the organization | Reports in the client portal ([built](roadmap.md#built)) |
| 13 | Report-ready email notices without results | Report-ready email notices ([built](roadmap.md#built)) |
| 14 | Amended reports that cite the version replaced and the reason | Amended reports ([built](roadmap.md#built)) |
| 15 | Panels | Panels ([built](roadmap.md#built)) |
| 16 | Add-on tests after receipt | Add-on tests after receipt ([built](roadmap.md#built)) |
| 17 | Specimen labels with barcodes and a scan page | Specimen labels and scanning ([built](roadmap.md#built)) |
| 18 | Derived specimens with lineage | Aliquots, blocks, slides and other derived specimens ([built](roadmap.md#built)) |
| 19 | Titre results | Titre results ([built](roadmap.md#built)) |
| 20 | Calculated results with formula and inputs shown | Calculated results ([built](roadmap.md#built)) |
| 21 | Critical results and a call log | Critical results and the call log ([built](roadmap.md#built)) |
| 22 | Supplied culture findings and identification history | Cultures and isolates ([built](roadmap.md#cultures-and-isolates)) |
| 23 | Susceptibility with laboratory-entered breakpoints and their edition | [Record a susceptibility](workflows.md#record-a-susceptibility) (built) |
| 24 | Narrative pathology with pathologist sign-out | [Record and sign out a narrative](workflows.md#record-and-sign-out-a-narrative) (built) |
| 25 | Images on results and in reports | [Choose images for a report](workflows.md#choose-images-for-a-report) (built) |
| 26 | Necropsy cases with gross findings, linked section results and dated disposition | [Record a necropsy case](workflows.md#record-a-necropsy-case) (built) |
| 27 | Runs with plate layouts and run sheets | [Runs and plate layouts](roadmap.md#runs-and-plate-layouts) |
| 28 | Run controls and acceptance by someone other than the operator | [Accept or reject a run](workflows.md#accept-or-reject-a-run) ([built](roadmap.md#run-controls-and-acceptance)) |
| 29 | Instrument and plate file import with saved mappings and the original kept | [Import a result file](workflows.md#import-a-result-file) ([built](roadmap.md#result-file-import-with-saved-mappings)) |
| 30 | Premises identification on sites and accessions | Premises on client sites ([built](roadmap.md#built)) |
| 31 | Herds, flocks, pens and tanks as subjects with counts | [Record a group](workflows.md#record-a-group) |
| 32 | Many animals on one accession | [Receive many animals](workflows.md#receive-many-animals) ([built](roadmap.md#built)) |
| 33 | Pooled specimens | [Record an existing pool](workflows.md#record-an-existing-pool) ([built](roadmap.md#built)) |
| 34 | Referral to another laboratory | Referral to another laboratory ([built](roadmap.md#built)) |
| 35 | Price lists and charge lines | Price lists and charges on accessions ([built](roadmap.md#built)) |
| 36 | Issued invoices and credit notes | [Invoices](roadmap.md#invoices) ([built](roadmap.md#built)) |
| 37 | Accounting CSV of issued invoices | [Accounting export of issued invoices](roadmap.md#accounting-export-of-issued-invoices) ([built](roadmap.md#built)) |
| 38 | Invoices in the portal | [Invoices in the client portal](roadmap.md#invoices-in-the-client-portal) ([built](roadmap.md#built)) |
| 39 | Recipients besides the submitter and a delivery record | [Built](roadmap.md#report-recipients-and-the-delivery-record) |
| 40 | Turnaround targets and overdue lists | Turnaround targets and overdue work ([built](roadmap.md#built)) |
| 41 | A JSON and CSV copy of each report version | Machine-readable copy of each report version ([built](roadmap.md#built), [format](report-data-v1.md)) |
| 42 | Catalog and reference data import and export | Catalog and reference data import from CSV ([built](roadmap.md#built)) |
| 43 | Submission requests from the portal | Submission requests from the portal ([built](roadmap.md#built)) |

Already in place for the first version: accounts with roles, capabilities and second factors,
optional single sign-on for staff through the laboratory's OpenID Connect provider, client
organizations, sites, contacts and portal access, audit and access records, page help, release notes
in What's new and the changelog, scheduled jobs, attachments and the demonstration.
