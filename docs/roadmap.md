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

Later widens the journey in the order the research found laboratories need it. First the ordering
and specimen work every section shares (panels, add-ons, labels, derived specimens), then the result
kinds of the sections (titres, calculated values, critical results, microbiology, pathology,
necropsy), then bench work (runs, controls, instrument files), then groups of animals and pooled
specimens for livestock and poultry work, referral, billing, delivery to more than the submitter, and
intake from clients. The item "Submission requests from the portal" completes the first version.
Regulatory and programme work follows (reportable conditions, official tests, staff authorization,
retention, custody), then the internal design for interfaces (code maps, external identifiers, an
export outbox), and the interfaces that wait for a partner.

Assistant access was added on 2026-12-09 ([open decision](#open-decisions) 11). People who use an AI
assistant for their work want it to look up an accession, a specimen or a result without copying
text by hand, and the Model Context Protocol is the common way an assistant connects to an
application. The server is part of the application, is off until the laboratory switches it on, and
acts as the signed-in person with that person's permissions. Its two items lead Later ([open
decision](#open-decisions) 12), so that the journey in Next is complete first and a look-up can
reach results and reports. Connections come first, with nothing from a record leaving, then look-ups
of what the person may already open. The laboratory decides which assistants connect and what they
receive, because whoever runs an assistant holds what is sent to it: the list of allowed assistants
starts empty, and owner and submitter details, premises numbers and text people wrote start off.
Each call is checked as the person stands at that moment, by the rules of the page that shows the
same record. Nothing is ordered, entered, reviewed or released through an assistant, and assistant
access adds no figure of its own.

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

### Independent review of results

- **Delivers:** a review queue of complete orders for holders of the capability Can review and
  release results. The reviewer sees the values, flags, intervals, comments and history, and accepts
  the order or returns it to the entrant with a reason. Someone who entered or changed any value of an
  order cannot review it, and the server refuses it. A reviewed order is locked: its values change
  only through an amendment. Each review records who and when.
- **Basis:** ISO/IEC 17025:2017 §6.2.6 (personnel authorized for reviewing and authorizing results),
  as reproduced in the FDA and Vet-LIRN white paper (2022); NAHLN Quick User Guide (results are
  messaged when "final and verified").
- **Depends on:** Enter results with species reference intervals.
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
  the accession.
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
  change, which stays in the application ([open decision](#open-decisions) 13). As later items add
  record types, each says which look-up and class it adds.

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
  telephone or in person: to whom, by whom, when, what was given and whether it was read back.
- **Depends on:** Enter results with species reference intervals.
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
  from a rejected run cannot be reviewed and are entered again on a new run.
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
  name of the laboratory that performed them.
- **Depends on:** Order tests on specimens; Release preliminary and final reports.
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

### Accounting export of issued invoices

- **Delivers:** a CSV of issued invoices and credit notes for a period, one line per charge, for the
  laboratory's accounting system.
- **Depends on:** Invoices.
- **Port from:** OpenBGA Environmental LIMS `commercial/invoice_csv.py`.
- **Leaves out:** formats of particular accounting packages.

### Invoices in the client portal

- **Delivers:** a portal list of the organization's issued invoices with their PDFs, for portal
  accounts the laboratory marks as billing contacts.
- **Depends on:** Invoices; Reports in the client portal.
- **Leaves out:** paying online.

### Report recipients and the delivery record

- **Delivers:** recipients on an accession besides the submitter (the owner or producer, a third
  party, another practice), each an organization or contact with a delivery method (portal, mail,
  fax); recipients with portal delivery see the accession in their portal and get the notice; and a
  delivery record per version and recipient, where staff record mail and fax sent by hand with who
  and when.
- **Depends on:** Amended reports.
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
  and never records receipt.
- **Depends on:** Reports in the client portal; Panels; Specimens, condition on receipt and
  rejection.
- **Port from:** OpenBGA Environmental LIMS `commercial/submissions.py` (a client-submitted request
  frozen at each submit, accepted into intake).
- **Leaves out:** requests from practice software; payment at submission. This item completes the
  first version.

### Reportable conditions and notification records

- **Delivers:** the laboratory's list of reportable conditions, each with the authority to notify, a
  category and target time the laboratory enters, the source it cites and a list version; rules that
  mark a reviewed result of a named test and value as matching a condition; a queue of matches with
  the time elapsed since review; and a notification record per match: authority, person, channel,
  time, case class and follow-up.
- **Basis:** read the cited text again before building. The National List of Reportable Animal
  Diseases is a proposed rule (APHIS page, last modified 2026-11-16); 9 CFR §147.52(f)(2) (infected
  flocks reported to the Official State Agency within 48 hours); 9 CFR §71.22(f) (reporting by
  timelines set at approval); each State's own list and timing.
- **Depends on:** Independent review of results.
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
  authorized for what.
- **Basis:** ISO/IEC 17025:2017 §6.2.5 and §6.2.6, as reproduced in the FDA and Vet-LIRN white paper
  (2022); 9 CFR §71.22(e) and (h) (training and proficiency certification for official testing).
- **Depends on:** Independent review of results.
- **Leaves out:** training records and competency assessments.

### Specimen storage, retention and disposal

- **Delivers:** storage locations; a retention class per test, with a longer period for positive
  results where the laboratory sets one; a list of specimens due for disposal; and disposal recorded
  with who and when, the record kept.
- **Basis:** 9 CFR §54.11(a)(6) and §55.8(d)(6) (records and specimens kept 1 year, positives 5
  years, for approved scrapie and chronic wasting disease laboratories), as examples of periods a
  laboratory enters.
- **Depends on:** Aliquots, blocks, slides and other derived specimens.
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
  or run between dates.
- **Basis:** ISO/IEC 17025:2017 §7.10 (nonconforming work), as reproduced in the FDA and Vet-LIRN
  white paper (2022).
- **Depends on:** Amended reports.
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
- For assistant access: a submission request that a client's assistant prepares for the client to
  send from the portal, files sent to an assistant, and assistants approved through the laboratory's
  identity provider instead of one person at a time.

## Not planned

| Left out | Why |
| --- | --- |
| Practice management, appointments and medical records of a clinic | Practice software does this; the LIMS receives what a practice submits |
| In-clinic analyzer software | Other products' work |
| Surveillance and herd databases of animal health authorities | They belong to the authorities; the LIMS exports to them |
| Payments, ledgers, statements and collections | They belong in the laboratory's accounting system; the LIMS exports invoices |
| Document control, training records, internal audits and corrective action | OpenBGA Lab Ops keeps quality records for a laboratory |
| Studies under Good Laboratory Practice and controlled-substance records | Different records with their own rules; not asked for by evidence |
| AI features inside the application, where it would call a model to draft, interpret, sort or decide | Not asked for by evidence, and they add a data processor the laboratory did not choose. Assistant access is a different thing: the application calls no model, and the laboratory chooses which assistant, if any, may connect |
| Reviewing, releasing or signing out through an assistant | Review, release and sign-out are a person's acts in the application. No look-up reaches them |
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
| 11 | Whether an AI assistant may connect to the application | Decided 2026-12-09: yes, through a Model Context Protocol server that is off until the laboratory switches it on and acts as the signed-in person. The application still calls no model itself |
| 12 | Where assistant access sits in the order | Two items at the head of Later, after the journey in Next is complete. The maintainers can move them |
| 13 | Whether an assistant may change anything | No. Ordering, receipt, results, review and release stay in the application. A request prepared by a client's assistant is being explored |

## Sources

Regulatory texts are United States federal sources unless a row names another. They explain why an
item exists and say nothing about what a particular laboratory must do. Each laboratory identifies
the rules, accreditation and contracts that apply to it.

| Source | Read | Note |
| --- | --- | --- |
| [FDA CVM Vet-LIRN and AAVLD white paper: Comparison of AAVLD Requirements 2021 and ISO/IEC 17025:2017](https://aavld.memberclicks.net/assets/1_Oasis2020/Accreditation/Accreditation_Explained/FDA%20White%20Paper._Accreditation%20of%20VetLIRN%20Laboratories_Comparison%20of%20AAVLD%20Requirements-2021%20and%20ISO%2017025-2017.pdf) (2022-08-15) | 2026-12-08 | Reproduces ISO/IEC 17025:2017 clauses beside the AAVLD Requirements 2021. The licensed ISO text and the current AAVLD document were not read, so clause numbers can differ |
| [AAVLD Requirements for an Accredited Veterinary Medical Diagnostic Laboratory](https://www.aphis.usda.gov/animal_health/nahln/downloads/AAVLD%20Requirements%202018.pdf), AC-1, version 2018-07 | 2026-12-08 | §5.10.8 to §5.10.10 (interim, final, supplementary and replacement reports). A later version exists and was not readable |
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
| For assistant access: the [Model Context Protocol specification](https://modelcontextprotocol.io/specification/2026-07-28), revision 2026-07-28, with its [changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) and [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) pages and its [security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices); [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html), [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414.html), [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html), [RFC 9207](https://www.rfc-editor.org/rfc/rfc9207.html) and the Internet-Drafts [draft-ietf-oauth-v2-1](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/) and [draft-ietf-oauth-client-id-metadata-document](https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/) | 2026-12-09 | A specification that changes: the revision before it, 2025-11-25, opened with a handshake and kept sessions. The RFCs were read as the specification cites them, not in full. Read the current revision again before building |
