# OpenBGA Veterinary LIMS workflows

This guide follows a submission from the client's practice to the report the client reads. The
first part describes what the application does today: signing in, setting up a laboratory, client
organizations and portal access, species and breeds, sections, specimen types and units, the test
catalog, animals, receiving accessions, code maps to external terminologies, recording specimens and their
condition on receipt, tracing derived specimens, announcements, account administration and the public demonstration.
[Planned journeys](#planned-journeys) follow, each marked **Planned** and linked to
the [roadmap](roadmap.md) item that builds it. The Help drawer on each staff and portal page lists
its fields, actions, permissions and messages. A demonstration installation uses synthetic
accounts and records.

Every journey works on a phone held in one hand: lists read as stacked rows, the main action of
each page sits in the thumb bar at the bottom, targets are at least 44 px, and nothing scrolls
sideways. Both light and dark themes are supported.

## Roles

A person's role decides what the menu shows and what the server allows. An account holds one or
more roles. Client portal accounts belong to one organization and hold no role.

| Role | Group name | What it does today |
| --- | --- | --- |
| Administrator | `admin` | Sets up the laboratory (profile, security settings, announcements, scheduled jobs, the accession number prefix) and does the work of every other role |
| Laboratory supervisor | `supervisor` | Creates and changes client organizations, sites, contacts and portal access; keeps species and breeds; records animals; receives, corrects and cancels accessions; records, decides and corrects specimens; keeps the rejection reasons; orders tests and cancels orders |
| Client services | `client_services` | Creates and changes client organizations, sites, contacts and portal access; records animals; receives, corrects and cancels accessions; records, decides and corrects specimens; orders tests and cancels orders; reads species |
| Technologist | `technologist` | Records animals; records specimens and decides them on receipt; orders tests; reads client organizations, accessions, worklists, species and the laboratory profile |
| Pathologist | `pathologist` | Enters results, keeps personal text snippets and, with the review capability, signs out narratives, gross findings and case summaries entered by others. |
| Billing | `billing` | Reads client organizations, animals, accessions, worklists, species and the laboratory profile |

Capabilities are explicit permissions for steps that need a named person rather than a role. They
can be given to a person (with a last day) or to a role group in the admin console. This release
defines one: **Can review and release results** lets a person with a staff role review results
others entered ([journey 5](#5-review-results)) and release reports
([journey 6](#6-release-a-report)). [Full access table](product.md#people-and-roles) Staff and Superuser status open only the admin console, which is deployment-owner
work, and give no role.

## Signing in and accounts

Sign in at `/accounts/login/` with the account the laboratory issued; there is no public
sign-up. Users can add an authenticator app and save recovery codes from the account menu. Where
the laboratory requires a second factor of their account, they set it up at sign-in before
anything else. Password resets and emailed sign-in codes depend on the deployment's email
settings; the demonstration sends no email.

Where the deployment configures the laboratory's OpenID Connect provider (single sign-on), a staff
member opens Single sign-on in the account menu, confirms it is them and signs in at the provider
once to link their account. From then on **Sign in with** the provider's name on the sign-in page
signs them in; their authenticator app is still asked for unless the laboratory's provider asks for
a second factor itself. The provider never creates an account or gives a role, and client portal
accounts sign in with their password. The demonstration has no provider.

Saving a change to an account or a role, the session limits or the second-factor rule asks the
person for their password again, and a code where their account has an authenticator app, unless
they confirmed in that browser in the last 5 minutes (Confirm it is you).

Sessions end after a period without activity and after a longest session, both set by the
administrator on Security settings, separately for staff and client portal accounts. Pages warn
before signing out and offer Stay signed in. Each person sees where their account is signed in
from the account menu and signs out the sessions they do not recognize. Sign-in history, also in
the account menu, lists their own recent sign-ins, sign-outs and failed attempts. A new client
organization form keeps what was typed when a limit signs the person out and gives it back once
after the next sign-in. [Sign-in limits behind a proxy](operations.md#sign-in-limits-behind-a-proxy)

## Setting up a laboratory

1. On a fresh database run `migrate`, `collectstatic` and `setup_lab` with the laboratory's name
   and the first administrator ([README](../README.md#set-up-your-laboratory)). The command
   creates the laboratory, the six role groups and the administrator, who also has Staff and
   Superuser status, and loads seventeen starter species by name. Running it again adds only
   starters missing by code and by name, and never changes a species that exists.
2. Sign in as that administrator. In **Laboratory profile** enter the address, phone, email and
   website, upload a logo, record the certificates the laboratory holds and the laboratory
   director, and name the security and privacy contacts (also reachable from **Security
   settings**). Each change to a contact asks for a reason.
3. In **Security settings** read what protects sign-in and sessions in this deployment, set the
   session limits for staff and client portal accounts, and choose which accounts must have a
   second sign-in factor.
4. Enter the laboratory's own statement of how long electronic records are kept in **Record
   retention** (edited in the admin console). The statement schedules nothing.
5. In **Accounts & roles** (the admin console) create the staff accounts and give each its roles.
6. Run `run_scheduled_jobs` every few minutes from the host's scheduler so notices are retried
   and kept typing is removed on time ([Scheduled jobs](operations.md#scheduled-jobs)). The
   **Scheduled jobs** page shows each job's last run.

## Client organizations and portal access

Laboratory supervisors, Client services staff and Administrators create and change these records;
every staff role reads them.

1. In **Client organizations** select **New organization**. Only the name is required. Add the
   type (practice, producer, animal owner, agency and so on), an account code, a parent
   organization such as a practice group, an account owner among the staff, and the mailing
   address. Search matches the name, account code, email, phone and city. **More filters** narrows
   by organization type and state, and finds organizations with no active contact.
2. On the organization's page add **sites** (a clinic, a farm or premises, a field or collection
   site) and **contacts**. A site of kind **Farm, ranch or premises** takes the premises
   identification number and the location identifier the State gave it; a number whose check
   character does not match is refused. A contact needs an email address or a phone number, has
   responsibilities that route work, and may serve listed sites or, with none listed, the whole
   organization. A contact is a record, not a sign-in account.
3. A superuser creates the organization's portal accounts with **Add portal account**. Select
   **Set access** on an account to link a contact and to choose whether it sees the whole
   organization or listed sites. For access needed only for a while, set **Last day of this
   access (optional)**; after that day ends in the laboratory's time zone the account sees only
   what it sent itself. Changing access that was saved before asks for a reason.
4. Select **Timeline** on the organization's page to read every recorded change to the
   organization, its sites, contacts and portal access, with who made it and why.

Changes need a reason where a record exists already, and are refused when someone else changed
the record after the form was opened. An organization, site or contact is deactivated, not
deleted, and stays readable with its history.

## Species and breeds

Laboratory supervisors and Administrators keep the laboratory's species under **Reference data**,
**Species**; every staff role reads them. Records and tests choose from this list.

1. Open **Species**. Search by common name, code, scientific name or breed, and filter by status or
   taxonomic group. Retire the starter species the laboratory never receives: edit the species,
   clear **Active** and give a reason. A retired species stays on the records that use it and is not
   offered for new ones.
2. To add one, choose **New species** and give its common name, a short code (letters are saved as
   capitals; the code never changes once saved), an optional scientific name and its taxonomic
   group. Clear **Uses castrated and spayed** for species whose animals are recorded only as male,
   female or unknown, such as poultry.
3. On a species' page, **Add breed** adds a breed by name, with an optional code that is unique
   within the species and never changes once given. Select a breed to correct or retire it. A
   retired species takes no new breeds until it is active again.

Each change is recorded with the values before and after and the reason, on the species' page or
the breed's form. The product ships no breeds and no codes from external terminologies.

## Sections, specimen types and units

Laboratory supervisors and Administrators keep three more lists under **Reference data**; every
staff role reads them. Tests, specimens and results choose from them as those items are built.
Each record has a short code (letters are saved as capitals) that never changes once saved, and is
retired instead of deleted: a retired record stays on the records that use it and is not offered
for new ones. The product ships none of these lists, and `setup_lab` loads none.

1. In **Sections**, choose **New section** and give its name, a code and, optionally, the
   **Lead supervisor**: an account with the Laboratory supervisor or Administrator role.
2. In **Specimen types**, choose **New specimen type** and give its name, a code, the
   **Container or tube** it arrives in, the **Coolant** it travels on (none, cold packs or dry
   ice) and whether it **Can be divided** into parts for several tests. Filter the list by coolant
   or status.
3. In **Units**, choose **New unit** and give the **Symbol** exactly as reports print it (capitals,
   µ and superscripts are kept, so `mg` and `Mg` are two units), a code, and optionally its
   **UCUM code** and a description. The product ships no UCUM codes: the laboratory fills them in
   where it sends results in messages.
4. Open a record and choose **Edit** to correct it or to retire it (clear **Active**). Every change
   needs a reason and is listed in the record's history with the values before and after.

## Animals and their identifiers

Client services, Technologists, Laboratory supervisors and Administrators record the animals the
laboratory receives specimens from, under **Clients**, **Animals**; every staff role reads them.
Each animal is kept under one client organization: the practice whose patient it is, or the
producer or owner.

1. Open **Animals** and search by name, number or identifier (spaces and hyphens in an identifier
   do not matter), or filter by status, species, organization or sex. A client organization's page
   lists its animals too.
2. To record one, choose **New animal**, or **Add animal** on the organization's page. Give its
   species, and its name, breed (from the species' list, or as written for a cross), sex, a date of
   birth or an estimated age (today is the day it was given unless another is entered), colour and
   markings and, for a practice's patient, the owner's name. Add a first identifier if it has one.
   The animal is numbered at once, such as `AN-000123`; the number and the organization never
   change.
3. On the animal's page, **Add identifier** adds another: a microchip, official animal
   identification number, NUES or other ear tag, tattoo, brand, registration number, the client's
   own number or another, each exactly as written. An official animal identification number must be
   15 digits and a microchip number 9 to 15 digits. When another active animal of the same
   organization holds the identifier, the form lists it; tick **This is a different animal: save
   anyway** to save.
4. An identifier's value never changes: select a wrong one, clear **Active** with a reason, and add
   the right one. **Edit animal** corrects the details or deactivates the animal, with a reason. A
   deactivated animal stays on the records that name it and takes no new identifiers.

Each change is recorded on the animal's page with the values before and after and the reason. The
owner's name is not shown in the history.

## The test catalog

Laboratory supervisors and Administrators keep the tests the laboratory offers under **Reference
data**; every staff role reads them, on a phone as well as a desktop. A test, a component and a
choice list each have a code that never changes once saved, and each is retired instead of deleted.

1. In **Choice lists**, choose **New choice list** for each set of answers a result is chosen from,
   such as Negative or Positive, then **Add value** for each answer, with the label reports print,
   its order and whether it reports an abnormal finding.
2. In **Tests**, choose **New test**. Give its name, a code, the section that performs it, a
   turnaround target as submitters read it (for example `1 to 2 business days`), the specimen types
   it accepts, the species it is offered for (none ticked means every species) and a note for
   submitters.
3. On the test's page, choose **Add component** for each line its result reports: a name, a code,
   the result kind and the print order. A numeric result has decimal places and, unless it has
   none, a unit. A choice result has a list. A text result needs neither. For a titre, enter
   the laboratory's **Dilution series** in increasing order, separated by spaces. Each entry uses
   `1:` followed by a positive whole number of up to 12 digits without leading zeros. For each
   species with a rule, enter its code followed by the last negative and first positive dilutions
   on one line under **Species cutoffs**. No series or cutoffs come with a new laboratory.
   For **Culture**, choose separate active **Amount list** and **Identification list** entries
   for the terms your laboratory uses on supplied records. Setup includes no default terms.
   A component's code, kind and lists never change. To replace one, retire the component and add another.
4. Each saved change to the test or its components is kept as a numbered revision under
   **Revisions**, and the newest is in force. Open an earlier revision to read the test exactly as
   it was. Orders and their results keep the revision that was in force when ordered. Retiring or reactivating the test alone makes no revision.
5. Filter **Tests** by section, species, specimen type and status, or search by a test's or a
   component's name or code. A test offered for every species is listed under any species.

### Set up a calculated result

Add the two numeric inputs to the same test first. Add another **Numeric** component and set
its unit and **Decimal places**. Under **Calculated numeric results**, choose the **Operation**,
**First input**, **Second input** and **Rounding**. Difference subtracts the second input from
the first. Ratio divides the first by the second. A sum or difference needs matching units on
all three lines. The laboratory chooses the unit for a product or ratio. No units are converted.

For a tie such as 0.625 at two decimal places, **Half to even** gives 0.62 and **Half away from
zero** gives 0.63. A calculated line can feed another calculation, which uses the rounded
number. A line cannot depend on itself. Before retiring an input, change or retire the lines
that use it. Existing orders keep the original settings.

## Panels

Laboratory supervisors and Administrators keep panels under **Reference data**, **Panels**. Every
staff role reads them. A panel orders several tests at once.

1. Choose **New panel**. Give its name, a code that never changes, the tests it orders and the
   species it is offered for (none ticked means every species).
2. A change to its name, tests or species needs a reason and is kept as a numbered revision. Open
   an earlier revision to read the panel as it was. Retiring or reactivating it makes no revision.
3. The panel's page warns when one of its tests is retired, reports nothing or belongs to a retired
   section. The panel cannot be ordered until that test is removed or reactivated.

To order one, open an accepted specimen and choose **Order a panel**. The page lists the panels
offered for the animal's species with their tests. A panel is not ordered for another species, even
with a reason: order its tests one by one instead. A test outside the catalog's rule for this
animal and specimen type needs the reason, as when it is ordered on its own. A test already ordered
on the specimen and not cancelled stops the whole panel: cancel that order first, or order the
panel's other tests one by one. Every test of the panel is ordered, or none. Each order shows the
panel it came from, as the panel stood when it was ordered. Cancel one test of a panel on its own
with a reason; the panel's other orders stay.

## Receive an accession

Client services, Laboratory supervisors and Administrators receive submissions under
**Accessioning**, **Accessions**; every staff role reads them. A portal account sees no accession
yet.

1. In **Accessions**, choose **Receive accession**. Choose the submitting organization and, when
   the animals belong to another organization the laboratory keeps (a farm a practice submits for),
   the owner or producer organization, then **Continue**.
2. Give the site, the submitting veterinarian (a contact of the submitting organization) and their
   licence or accreditation number where given, the client's reference, the owner's name when the
   owner is a person, the bill-to organization (the submitter unless changed), the collection
   premises (a farm, ranch or premises site of the submitter or the owner organization, listed with
   its premises identification number and location identifier), the collection date,
   when it was received and by whom (now and you, unless changed), how it came (courier, mail,
   drop-off, other), routine or STAT, the purpose of testing and the clinical history.
3. Under **Animals**, search the submitter's and the owner organization's animals by name, number
   or identifier. For an animal the laboratory does not have yet, choose **Add new animal** and give
   its organization, species, sex and, where known, name, breed, date of birth or estimated age and
   an identifier; **Remove** takes a row out. A new animal is numbered with the accession; an
   estimated age is the age on the collection date, and a practice's new patient takes the owner's
   name given above.
4. Choose **Receive accession**. The accession is numbered at once, such as `26-000123` (the year
   of receipt in the laboratory's time zone and a sequence that starts again each year), and keeps a
   copy of each animal's species, breed, sex and age at collection: a later change to the animal
   does not change it.
5. On the accession's page, **Correct details** changes any detail except the number, the
   submitting organization and the animals, with a reason. A corrected collection date works each
   animal's age again from what was copied on receipt. The collection premises offered are the
   submitter's and the stored owner's; to choose a premises of a new owner, save the owner first.
   **Cancel accession** cancels it with a reason; it keeps its number, which is
   never given again, and is not changed after.

Find accessions in the list by number, client's reference or an animal's name, number or
identifier, and filter by status, priority, organization (the submitter or the owner) and the days
received. Each change is recorded on the accession's page with the values before and after and the
reason; the licence number and the owner's name are recorded as changed, never shown. An
Administrator sets the number prefix (up to four letters, for new numbers only) with **Accession
numbers** on the list.

## Code maps to external terminologies

Laboratory supervisors and Administrators keep **Code maps** under **Reference data**; every staff
role reads them. A map links one of the laboratory's records to a code in an external code system,
such as LOINC, SNOMED CT, UCUM, a NAHLN value set or another system the laboratory names. The
product ships no codes of any external code system: the laboratory enters the codes it uses under
its own licences for each system, and `setup_lab` loads none.

1. Choose **New map**. Pick the **Kind of record** and write its **Local code**: the record's own
   code, or for a breed, a test component and a result choice the code it belongs to first and a
   slash (`DOG/BEAGLE`, `CBC/WBC`, `POS-NEG/POS`). The record need not exist yet, and the map stays
   when the record is retired.
2. Give the **Code system**, the **Code** exactly as the system writes it, optionally the **Display
   text** and **Release**, and the day it is **In use from**. A record has at most one map in a
   system in use on any day: a map that would overlap another is refused and names it.
3. To change what a map says, open it and choose **Correct or end**. The code, display text,
   release and note can be corrected with a reason. What a map points at and its first day never
   change: to map the record to another code from a later day, give the map an **Ends on** day,
   today or later, and add another map from that day. An end is never removed, and maps are never
   deleted.
4. To add many maps, choose **Import**, download the blank file, fill in one row per map and choose
   **Preview**. Refused rows are listed first with their reasons; when none is refused, **Import
   maps** adds every row or none. Rows already mapped are left as they are. The file is read and not
   kept: the history keeps its SHA-256 checksum and the counts.
5. **Not yet mapped** lists the records of a kind with no map in a code system, for example the one
   a message needs, and its **Map** link starts a map for a row.

Each change is recorded on the map's page with the values before and after and the reason.

## Reference intervals

Laboratory supervisors and Administrators keep the laboratory's reference intervals under
**Reference data**; every staff role reads them and uses **Which interval applies**. The product
ships none: each is the laboratory's own.

1. In **Reference intervals**, choose **New interval**, or **Reference intervals** on a test's
   page. Choose a numeric component, the species and, where the laboratory has a separate interval,
   a sex, an age range (from a lower age, included, to under an upper age, in days, weeks, months
   or years) and a breed. Give a low limit, a high limit or both, as the laboratory writes them,
   the source and the first day in use. The interval is in the component's unit. To mark critical
   results, enter the laboratory's **Critical low limit**, **Critical high limit** or both.
   Leave both blank if the laboratory uses neither. These limits are separate from Low and High.
2. The most specific interval that matches an animal applies: one for its breed first, then one
   with an age range, then by sex (Castrated male or Spayed female before Male or Female, which
   include castrated and spayed animals, before every sex). An animal whose sex, age or breed is
   not known gets an interval that does not set it. Two intervals that would match the same
   animal on the same day equally are refused, naming the one already kept.
3. To replace an interval, open it and choose **Edit interval**: give the day it ends, today or
   later, with a reason, then add the new interval from that day. Only the source and the end
   change; what an interval applies to and its limits never do, and nothing is deleted.
4. **Which interval applies** takes a test, a species and, where known, the sex, age and breed,
   on a day, and lists for each numeric component the interval that applies and the less specific
   ones it was preferred to.
5. A component's unit does not change while one of its intervals has not ended.

## Specimens on an accession

Client services, Technologists, Laboratory supervisors and Administrators record the specimens of
an open accession and decide each on receipt; Client services, Laboratory supervisors and
Administrators correct them; every staff role reads them. A cancelled accession takes no specimen
and its specimens are not changed.

1. On the accession's page, under **Specimens**, choose **Add specimen**. Choose the animal and the
   specimen type, give the number of containers, and change the collection date only when this
   specimen was collected on another day than the accession's.
2. Record the coolant as found when the package was opened (none, cold packs still cold or warm,
   dry ice present or gone) and any container problems: broken, leaked, unlabelled, wrong tube.
3. Decide it: **Accepted**; **Accepted with a deviation**, describing the deviation, whether the
   client was consulted and asked for testing to go ahead, and the statement the report prints
   naming the results it may affect; or **Rejected**, with a reason from the laboratory's list and
   a note. **Not decided yet** leaves it pending: open it later and choose **Record decision**.
4. Choose **Record specimen**. It takes the accession number and its place on the accession, such
   as `26-000123-1`; the identifier is never given again, also after a rejection or a cancellation.
5. On the specimen's page, **Correct specimen** changes what was recorded, the decision included,
   with a reason; a decided specimen is not put back to undecided. The history keeps every earlier
   value with who, when and why.

A pending or rejected specimen takes no tests; a rejected one is listed on the report with its
reason, and an accepted one with a deviation carries its statement. A Laboratory supervisor keeps
the reasons under **Reference data**, **Rejection reasons**: each has a code that never changes and
the wording the report prints, and is retired rather than deleted. The product ships no reasons.

## Record a derived specimen

1. Open the specimen used to make the new one. On an open accession, client services,
   technologists, supervisors and administrators can choose **Add derived specimen** once the
   received specimen has been accepted, including with a deviation.
2. Choose the kind and the laboratory's specimen type, enter the date made, then save. A block
   made from `26-000123-1` might be `26-000123-1.1`. Its first slide is `26-000123-1.1.1`.
3. Open the new specimen to see its ancestors and any children. Follow the links back to the
   received specimen for the receipt decision and any deviation. Open the accession to see all
   its specimens in family order.
4. Choose **Order tests** on the specimen used for the test. The catalog uses that specimen's
   type and the animal's species. Each specimen keeps its own orders.
5. Client services, supervisors and administrators can correct the kind, type or date with a
   reason. The record keeps its parent and identifier. A received specimen with descendants
   cannot be rejected or reassigned to another animal.

## Order tests on specimens

Client services, Technologists, Laboratory supervisors and Administrators order tests on an
accepted specimen (with or without a deviation) of an open accession; Client services, Laboratory
supervisors and Administrators cancel an order; every staff role reads orders and worklists.

1. On the accession's page, under **Orders**, choose **Order tests on** the specimen, or open the
   specimen and choose **Order tests**.
2. Tick the tests asked for. The boxes are the tests the catalog offers for the animal's species
   (every species when a test names none) that accept the specimen's type. A test already ordered
   on the specimen and not cancelled is not offered again.
3. To order another active test, choose it under **Other tests, outside the catalog's rule** and
   write the reason; the order keeps the reason for a supervisor to read.
4. Choose **Routine** or **STAT** (the accession's priority to begin with) and who asked: the
   submitter on the submission form, or the laboratory. Choose **Order tests**.
5. Each order keeps the test's revision as the catalog described it then; its page lists the result
   lines that revision prints, in order.
6. To cancel an order before its results are entered, open it and choose **Cancel order** with a
   reason. The same test can then be ordered again.

A specimen with an order that is not cancelled is not rejected, and its type or animal is not
corrected, until the order is cancelled. A cancelled accession takes no order and its orders are
kept as they were; they leave the worklists. The accession stays **Received** while tests are
ordered and moves to **In progress** once one of its orders has results.

Under **Accessioning**, **Worklists** lists the sections with their open and STAT orders. A
section's worklist lists the orders of its tests still to be worked, STAT first and then the oldest
received, with the accession, animal, specimen, test, priority and the days since the accession was
received, counted in the laboratory's time zone. It reads as a table on a desktop and as cards on a
phone.

## Identifiers from other systems

Client services, Laboratory supervisors and Administrators record on an accession or a specimen
the numbers other systems give it; on an animal, so do Technologists (the roles that keep
animals). Every staff role sees them. These are other systems' numbers for the laboratory's records
(a practice's visit or requisition number, a referral laboratory's accession number, a state record
number), not the animal's own identifiers such as a microchip or an ear tag, which stay under the
animal's **Identifiers**. Nothing is fetched from the other system.

1. A Laboratory supervisor keeps the list under **Reference data**, **External systems**: a code
   that never changes, the system's name and the scheme (which of its numbers, for example
   **Visit number**). A system with two kinds of number is two entries. A system is retired rather
   than deleted; a retired one takes no new identifiers and keeps those it gave.
2. On the accession's, animal's or specimen's page, under **External identifiers**,
   choose **Add external identifier**. Choose the system and type the number exactly as it
   appears there. It is kept as written; capitals and spaces are ignored when numbers are compared, and
   punctuation is not. Among identifiers that have not ended, one system gives a number to one
   accession, one animal and one specimen at a time: a number another record of that kind already
   carries is refused, naming that record.
3. Open **External identifier actions** beside the number. Choose **Correct external identifier**
   to fix how it was written and give a reason. The history keeps the earlier value. Choose
   **End external identifier** when the number was recorded on the wrong record or is no longer
   used. Give the reason for ending it. The ended number stays in the list and can be given to
   the right record.
4. Find a record by another system's number from the **Accessions** or **Animals** list search,
   or under **External identifiers**, which also finds specimens and lists numbers that have
   ended.

A cancelled accession and its specimens take no new or corrected identifier, and an inactive animal
takes none until it is reactivated; an identifier on them can still be ended.

## Specimen labels and scanning

Client services, Technologists, Laboratory supervisors and Administrators print labels; every staff
role scans.

1. On the accession's page, under **Specimens**, choose **Print labels** (or **Print labels** on a
   specimen's page for that one). Each specimen is listed with what its label says: the identifier,
   the animal's name and number, and the specimen type. Tick the specimens to print, give the copies
   of each (one for each container, or spares) and choose **Print labels**.
2. The labels open as a PDF, one label to a page at the laboratory's label size. Print it at actual
   size on the label printer. Each label carries the identifier as text, as a Code 128 barcode and
   as a QR code; the codes hold the identifier only.
3. Printing again is a reprint and is recorded the same way: the page shows how many times each
   specimen's labels were printed and lists every print with who, when, the specimens and the
   copies.
4. To open a specimen from its label, choose **Scan a specimen** and scan the barcode or QR code with
   a scanner that types like a keyboard, type the identifier and press Enter, or, where the browser
   can read codes (Chrome on Android, for example), choose **Use the camera**. The identifier is
   looked up exactly and the specimen's page opens.

A rejected specimen, and every specimen of a cancelled accession, takes no label; the scan page still
opens them. A name the label font cannot draw as written (a right-to-left script, a script it lacks,
or an invisible character) prints the animal's number or the type's code instead, and the page says
so before printing. A Laboratory supervisor sets the label size under **Setup**, **Label size**; until
then labels are 2 × 1 inches.

## The dashboard

Every staff person lands on the dashboard of their role. A person with several roles chooses
another under the title; the choice has its own address and is kept for the next visit. Each
dashboard answers what needs the person now, then what is at risk. Every count, and every part of
one (STAT, received before today), opens its list with the same filters and the same number.

Client services start the day from **Needs you now**: decide the specimens not decided yet
(oldest first; the part received before today has waited longest), record the specimens of
accessions that have none, and add a contact to active organizations that lack one. Under
**At risk**, open the deviations where the client is not recorded as consulted, call the client
and correct the specimen with what was agreed. **Received today** counts the day's accessions,
with the STAT part. The **Specimens** list under **Accessioning** gives every staff role the same
filters: decision, cancelled or not, received and decided dates, client consulted and the reason
for rejecting.

Technologists start from their dashboard's section rows: the section with STAT orders first,
then the one whose oldest order has waited longest. The count opens that section's worklist;
STAT, Overdue and Due today open the same orders filtered.

Supervisors start from the sections they lead (STAT and overdue first, and orders placed outside
the catalog's rule), then what is stuck at receipt; each month they read the receipt outcomes and
follow a count to the specimens behind it.

Administrators start from whether the laboratory's jobs and email are running: failed jobs and
notices open the Scheduled jobs page, and At risk says in words whether the scheduler runs.

## Turnaround targets and overdue work

From the dashboard, follow a section's overdue or due-today count to its open orders.
Open **Turnaround** under **Accessioning** to include other deadlines or sections. STAT
orders come first and use the same business-day target as routine orders.

A supervisor or administrator can set the laboratory's working weekdays, add a named holiday,
and set a whole number of business days for a test. A new laboratory starts with Monday through
Friday as working days. A one-day target counts the first working day after the local date of
receipt. A zero-day target falls on the receipt day if it is worked, or the next working day.
An order without a numeric target has no due date. The catalog's text for submitters stays
independent of this calculation.

For monthly counts, choose the month in which the laboratory received the accession. Completion
on the due day counts as on time. The report identifies orders missing a target or a completion
time. Cancelled orders and orders on cancelled accessions leave the queues and the counts.
Both reports calculate deadlines when opened, so changing a holiday, weekday or target can
change an earlier month's figures.

## Enter results

Technologists, pathologists and laboratory supervisors (and administrators) enter results.

1. Under **Accessioning**, open **Result entry** and choose the section, or open the accession and
   use its **Results** panel. A section's list shows its open orders, STAT first and then the oldest
   received, with how many lines have a result.
2. Open the order and choose **Enter results**. There is one line for each component of the test as
   it was ordered. Type a number in the unit shown (choose **<** or **>** first for a value beyond
   what the method measures), choose a value from the list, or write text. For a titre, type
   the reported dilution from the series shown, including any **<** or **>** before it in the
   same field. Write **Not done
   because** instead of a value for a line that was not done. A comment on the order has its own
   page: choose **Write a comment** (or **Change the comment**, with a reason) on the order's page.
3. Choose **Save results**. Each number is compared with the reference interval for the animal's
   species, sex, breed and age on the collection day, as the accession copied them; the result
   keeps that interval and shows low or high, or says that no interval matches. The order and the
   accession move to **In progress**.
4. When every line has a value or a reason it was not done, choose **Mark complete**. The time of
   the first completion is what **Turnaround** counts against the order's due date.
5. To change a saved value, type the new one and give the reason. The earlier value stays in the
   order's history, which the order's results page shows with who changed it, when and why.

A number is kept exactly as typed: entry refuses what it would have to round or could misread (a
decimal comma, an exponent, a plus sign, more decimal places than the line reports) and says what
to change. A value after **<** or **>** is flagged only when every value it allows lies outside the
interval. If someone else saves the order, or a unit or list value is corrected in the catalog,
while the form is open, nothing is saved and what was typed is kept. A cancelled order or
accession, a reviewed order and a specimen that may not take tests take no results.

A titre keeps the reported dilution, qualifier and exact reciprocal. The order keeps the
laboratory's cutoffs for the species on the accession, even after a catalog edit. A value at or
below the negative cutoff is **Negative**. A value at or above the positive cutoff is **Positive**.
A value between them is **Suspect**. A qualified value gets an interpretation only if the
qualifier makes it certain. If the value could span outcomes or the order has no rule for that
species, the result says why. Review, history and reports show the dilution and the saved outcome.

### Record a supplied finding

On a **Culture** line, copy **No growth** or **Growth** from the supplied record. No growth
has no references. For Growth, match each number on the record to an existing isolate number
under this order's specimen. Choose its reported **Amount** and **Identification** from the
laboratory's lists. Leave both fields blank for numbers absent from the record. You need at
least one amount for Growth.

If the record gives an amount without an identification, leave **Identification** at **Not
supplied**. Check that **Identification pending** appears after saving. The order can go to
independent review. Any released copy stays preliminary while an identification is pending.
The printed note keeps the amount and reference number.

To record a later or corrected identification, give a reason and check the earlier wording
in **History**. If the finding has already been released, a supervisor must
[open an amendment](#7-amend-a-released-report) and the order needs independent review again.
The earlier version stays available. The fresh demonstration includes an open **DEMO-FIND**
order with an invented **No growth** entry.

### Record and sign out a narrative

A supervisor or administrator chooses **Narrative** as the component's **Result kind**.
A fresh demonstration includes an open **DEMO-NARR** order with invented text.

1. On **Enter results**, copy the supplied wording into **Gross description**, **Microscopic
   description**, **Diagnoses** and **Narrative comment**. Enter one diagnosis per line.
   Only the diagnoses are required. An alternative is **Not done because** with the sections
   and **Report content** left empty.
2. Under **Report content**, choose **Full report** for all filled sections or **Diagnosis
   only** to keep both descriptions and the narrative comment within the laboratory. The
   separate order comment always prints. Save the results and mark the order complete.
3. An independent pathologist with **Can review and release results** checks every section,
   the print choice and any other results on the order. Choose **Sign out and approve**,
   enter **Your password** and select **Save review**. This signs the complete order, even
   when the narrative was marked **Not done**. A reviewer can instead return it with a reason.

Pathologists and administrators can keep reusable wording in **My snippets**. When entering
a narrative, choose a snippet and its destination in **Insert into**, then select **Insert
snippet**. Edit the inserted text as needed. Changing or retiring a snippet leaves results
already entered unchanged.

Anyone who entered or corrected any value on this order must leave sign-out to someone else.
The report shows the pathologist's name and the sign-out time. Correcting a released narrative
requires an amendment, a reason and a new sign-out, even if only an internal description changes.

### Choose images for a report

1. On **Order results**, open **Images and files** and select **Add file**. Choose one
   file within the size shown. An order can have up to 20 current files. For a still image
   of up to 16 million pixels, write a one-line **Caption**. Leave the caption blank for
   other files. The system checks the file type and records the original's SHA-256 checksum.
2. Select **Print in report** for pictures clients should see. Check the picture itself
   and the caption for private details. Up to 12 pictures can print across the accession.
   Select **Add file**, then check the preview. A new demonstration's **DEMO-NARR** order
   shows one diagram chosen for the report and one kept for staff.
3. Before review, use **Edit image** to change the caption or choice with a reason.
   A supervisor or administrator can **Withdraw file** with a reason. Staff can download
   current originals. Withdrawn originals are available only to supervisors and administrators.
4. An independent reviewer checks **Images for the report** before accepting the order or
   signing out. Anyone who added, changed or withdrew an image on that order cannot review
   it. Check the copies and captions again before release. The PDF includes both and the
   [JSON includes captions](report-data-v5.md). The results CSV keeps its existing columns.

To correct a released picture, open an amendment and select a result on the same order.
Change the picture selection or caption, mark the order complete and obtain a fresh review.
Changes to staff-only files alone do not count as a correction. Earlier reports stay available
with their original pictures.

### Record a necropsy case

For a laboratory that uses this feature, a supervisor or administrator sets the specimen
type **Code** to `BODY` and allows that type on a test with one **Text** component. Choose
a clear component name such as **Gross findings**. The code identifies the type even if its
name changes. This is a local convention. It does not turn other orders into cases.

1. On an existing order for a received, accepted **BODY** record, choose **Record necropsy
   case** before entering results. A result entrant records the supplied **Gross findings**.
   The first save records the time and author. Each order has its own case.
2. Under **Necropsy case**, check the animal and **Section results**. Links follow existing
   derived specimen records for that same animal, body and accession. Orders from other
   sections appear with their current review status. Cancelled orders are excluded.
3. Select **Mark complete**. An independent pathologist with **Can review and release
   results** checks the findings and chooses **Sign out and approve** with their password.
   A releaser can now issue a preliminary report while the summary is pending.
4. A result entrant chooses **Record summary**. Once the findings and linked results have
   independent approval, a pathologist with the review capability chooses **Sign case summary**,
   checks the summary and results together and enters their password. Anyone who wrote or
   changed the summary, a covered result or an image on a covered order cannot sign.
5. Check **Release report**. Each case needs a current signed summary for a final version.
   A change to the linked orders or their approvals requires fresh sign-out. Previous
   reports keep their original wording and files.

Staff can use **Record disposition** to record the supplied choice and date, including
after release. Choose **Cremation**, **Disposal** or **Return** and a date from receipt
through today. The disposition and its history stay with staff and do not affect release.

Before review, use **Results and history** to correct the gross findings. Give a reason
for changes. To correct released wording, a supervisor selects the result or the case
summary in an amendment. Sign the corrected findings and check the summary again.
A selected summary needs changed wording and a new signature before release.

### Assign and find pathology cases

On the **Pathologist** dashboard, select **Your cases** to find your open narrative and necropsy
orders. The parts show **STAT**, **Overdue** and **Due today**. The oldest date uses the
accession’s receipt. **Cases nobody has taken** opens unassigned work. Select **Only one open**
under **Your cases waiting on other sections** to see cases with a single other-section order
still ordered or in progress.

In **Case assignment** on the order or case record, choose **Take case** to take unassigned work.
A supervisor chooses **Assign pathologist** and selects an active pathologist. Supervisors can
also reassign the case or select **Clear assignment**. Give a reason when changing an existing assignment.
The case history keeps the past assignments, who made each change, and when. Independent review
and sign-out continue to require **Can review and release results**.

In **Pathology cases**, a supervisor may open **Preliminary report deadline** and set the number
of elapsed hours from the first gross findings. Once the deadline is set, the dashboard shows
cases beyond it with no released report on the accession. Clear the hours to hide the alert.

### Check a calculated result

Enter the inputs and choose **Save results**. Each calculated line shows the formula, rounding
and the saved inputs with their revision numbers. **Waiting for** identifies a missing input.
When both are saved, the line shows **Not done** and a reason if either was not done, either has
a qualifier, the divisor is zero or the rounded answer exceeds 12 digits before the decimal point.

To correct a calculation, change its input and give the reason. Every calculation that uses that
input updates in the same save. Review the formula and inputs on **Review results**. The order's
history keeps each calculation even if the rounded value stayed the same. The demonstration's
**DEMO-CALC** order has an invented ratio to try.

## Record a call

Every staff role can read **Critical results without a call** and the accession's **Call log**.
Technologists, Pathologists, Laboratory supervisors and Administrators can record calls.

1. Open **Critical results without a call** from the menu or from the Technologist, Pathologist
   or Laboratory supervisor dashboard.
   The count is for current result revisions. **Marked** shows when each was saved, oldest first.
   A number must be strictly past a critical limit in the same unit. With `<` or `>`, every
   possible value must be past that limit. A critical mark can appear alongside Low or High.
2. Choose the accession to open **Call log**. You can also open it from the accession's **Results**
   or from **Order results**, including for results without a critical mark.
3. For a conversation that took place, choose **Record call**. Give the recipient, choose
   **Telephone** or **In person**, enter the actual call time in the laboratory's time zone,
   and say whether the recipient read the results back. Select each revision given and save.
   Your account is the caller. If a selected result changed, check the new revision before saving.
4. For another conversation, record another call. To fix an error, the caller with entry access
   or a supervisor can choose **Correct call**, make the correction and give a reason. Choose
   **Withdraw this call** for a whole record entered in error. The history keeps every version.

The list clears a result once a current call record names that revision. Removing the last such
link puts it back. A new critical revision appears even if its rounded value is unchanged. The
laboratory sets its own deadlines. Recording a call sends no message and leaves review, release
and reports unchanged.

## Release a report

A holder of **Can review and release results** releases an accession's report once at least one
of its tests is reviewed.

1. On the accession, the **Reports** panel lists the versions released so far. Choose **Release
   report**.
2. Check the next version and the versions it replaces. It stays **preliminary** while a test,
   specimen decision, identification or case summary is pending. Unreviewed tests appear without values.
   A **final** report requires every test reviewed or cancelled, a decision on each specimen and no
   pending identification or case summary. When it cannot be released (nothing reviewed yet, nothing new since the
   last version, a cancelled accession, the laboratory's address missing) it says why.
3. Choose **Release report**. The version takes its number, such as `26-000123-R1`, and its PDF is
   made from what the page showed and kept with its checksum. It never changes. If a test is
   reviewed or returned, or a detail changes, while the page is open, nothing is released and the
   page shows the report as it reads now.
4. Each version's page shows what it reports, what it replaces and what replaced it. Every staff
   role can use **Download PDF**, **Download JSON** and **Download CSV** for each version. The
   CSV has one row per reviewed result line and one for each signed case summary. Each download is recorded.
   [Report data format](report-data-v1.md)

The PDF carries the laboratory's name and address, the report number and the page number on every
page, and ends with **End of report** and the number. A test ordered after the final version is
reported by a next version, which replaces the final one. The accession's status follows: it reads
**Preliminary** while work is pending, **Final** once complete or **Amended** for a complete
amendment. A later test makes the accession **Preliminary** again until it is reported or cancelled. An accession with a
released version is no longer cancelled. The **Accessions** list's filter **Report:
Reviewed, not yet released** finds accessions whose latest accepting review has yet to be
reported. It includes orders reviewed again for an amendment.

Each release records [report emails](#report-emails) for the submitting organization.
The report stays released even if delivery fails.

## What a portal account sees

A portal account signs in at the same page and lands on the portal home. Its first panel, **Your work
at the laboratory**, counts **new reports** (current versions released in the last 30 days
that the account has yet to download in any format) and submissions **at the laboratory**
(Received, In progress or Preliminary). Each count opens the filtered Reports list. Below, it shows the
organization's details, the sites and contacts that the account's access allows, and the
laboratory's name, address and contact details. The account cannot change any of it; it asks the
laboratory. An account with no access set, or after its last day, sees no sites and only the
contacts who serve the whole organization. Staff-only notes and site instructions are never
shown. The portal has a top navigation bar and no sidebar.

**Reports** lists the submissions the laboratory received from the organization that the account may
see (all of them with access to the whole organization, or those sent from its sites), newest
first, each with its number, your reference, the animals, the date received, its status and its
current report, which opens in one tap. Search by your reference, the accession number or an
animal. Tap an accession to see every released version, the current one first and the others
marked as replaced. An amended report explains the correction and names the version it
replaces. Until release you still see the old reference, animal details and dates, even in search.
Choose **PDF** on its row, or open **Actions** and choose **JSON** or **CSV**.
Each download is recorded. Downloading the current version in any format clears it from
**New reports** for your account. An account with no access in force sees no submission.

## Report emails

When a preliminary, final or amended report is ready, the laboratory can email you its name, the
accession number, your reference if supplied and a link to the submission in the portal.
Sign in to download the report. The message says when a report was amended. It contains no correction
reason, results, animal names, owner names or PDF.

1. Open **Preferences** in the portal. **Email me when a report is ready** starts checked.
2. Clear the checkbox to stop getting these emails for this account, or check it to start again.
3. Select **Save preferences**. You return to Home. Your portal access and security emails stay
   the same.

The laboratory also sends notices to active contacts with an email address and the **Results
and reports** responsibility at the submitting organization. A contact with no sites listed
receives notices for the whole organization. Otherwise the submission must come from an active
site they serve. Ask the laboratory to change this contact if you still receive emails.

An address shared by a contact and an account gets one notice per version. Before each attempt
the laboratory checks that at least one original account or contact still qualifies at the same
address. Changing your address does not forward an old notice.

## Announcements

Administrators publish notices from **Announcements** for staff (the dashboard), clients (the
portal home) or the sign-in page. A notice has a title, a message, an importance and an optional
start and end time. Status (Scheduled, Showing, Ended or Withdrawn) is worked out from the times
and cannot be set by hand. **Withdraw** stops a notice at once and cannot be undone. The sign-in
page is public: put nothing about clients or the laboratory's operations there.

## Account administration

Only an account with Staff and Superuser status opens **Accounts & roles**. There a superuser
creates and changes accounts (name, email, organization for a portal account, roles, Active),
sets a person's password, ends sessions and removes a lost authenticator. A role group's page
holds its permissions; its members are chosen on each account's page.
Every save asks for confirmation (Confirm it is you) and is recorded with the values before and
after, never a password.

- **Deactivate** an account instead of deleting it. The page shows what the account holds, asks
  for a reason, ends every session of the account and records what it held. Roles and portal
  access stay on a deactivated account and give nothing until it is made active again.
- **End sessions** ends every session of an account without deactivating it, with a reason.
- **Mark a password as compromised** when someone else may know it: its sessions end, the
  password no longer signs the account in on its own, and the person must choose a new one.
- Where the deployment sends email, the account holder is told when an authenticator app is added
  or removed, when recovery codes are issued, and when a superuser marks their password.

## Time zones and notifications

Forms and pages use the deployment's time zone (`TIME_ZONE`). The laboratory profile records the
zone selected at setup; an administrator can align the profile's copy with
`setup_lab --sync-timezone`. The application records each email notice with the change and
sends it after the change commits. A failure leaves the change in place and the scheduled jobs
retry it. With email off, notices stay **Not sent**.

## The public demonstration

As `demo_client`, try **Preferences** in the portal. As `demo_admin`, open **Scheduled jobs**
and look for **Report ready** under **Email notices**. The demonstration records eight notices
as **Not sent** for the practice's two releases and the farm's two preliminary versions. A
separate example shows a failed account notice. As `demo_client_farm`, open `DF-0912` to read
the latest amendment and download the original report.

The demonstration has example records for "Example Veterinary Diagnostic Laboratory": one staff
account per role (`demo_admin`, `demo_supervisor`, `demo_technologist`, `demo_pathologist`,
`demo_client_services`, `demo_billing`) and two portal accounts. `demo_client` belongs to a
companion-animal hospital and sees its whole organization; `demo_client_farm` belongs to a dairy
farm and sees one premises until a last day about three months ahead. The starter species carry a
few breeds each, with one dog breed retired as a duplicate. The sections, specimen types and units
each include a retired example. The laboratory can supply UCUM codes for the units. The
example organizations have a few animals each: a practice's patients with their owners' names, a
dairy's cows with official ear tags, horses and a goat, one identifier deactivated as mistyped, two
calves sharing a farm tag and one animal deactivated. The test catalog includes examples for every
species and others for named species. One test, one component and one choice value are retired.
A changed test retains its earlier revision. Sign in as `demo_pathologist` to see the assigned
`DEMO-CASE` order and the unassigned `DEMO-NARR` order on the Pathologist dashboard.
Three panels show panels: a canine wellness screen, a liver profile with bile acids added in its
second revision, and a retired feline screen.
Invented reference intervals for the blood count and the chemistry profile, for dogs and cats, show
the intervals: most by species, some by sex, by age and by breed, one ended and replaced and one
due to be replaced next month, each marked as demonstration values.
Six accessions have been received over the last days: a practice's dog with its owner named, a
STAT cat, a mixed clinic's submission for the dairy with a heifer recorded on receipt, an agency's
surveillance submission, and an owner's horse for export received twice, the second cancelled; one
has a corrected reference in its history. Fourteen code maps to invented codes in an invented code
system, each marked **Demonstration value**, show the code maps, one record with an earlier map that
has ended.
The specimens on those accessions show each decision: serum and urine accepted, whole blood accepted with a deviation for the STAT cat, feces rejected for the heifer
with five example rejection reasons to choose from, a serum collected the day before its
submission, and a citrate plasma not decided yet. The surveillance calf's serum has two
demonstration aliquots, and a portion taken from the first has its own BVDV-PCR order, still open
and waiting for its results. Identifiers from other systems show the
hospital's visit numbers on its accessions (one corrected with its reason) and patient numbers on
its animals, the agency's record number on its survey, and a referral laboratory's number ended on
the accession and added to its specimen, with one system retired. The dog's chemistry profile and
heartworm antigen, ordered together as the wellness screen, have results and are complete: one
value low, one high, one with no matching interval, one below what is measured, one line not done, a comment, and one value changed with its
reason. In Serology, **DEMO-TITRE** has an open order on the practice dog's serum. The
dilution series, cutoffs and reported value are invented examples. The STAT cat's blood count is
in progress. Every
value is invented and marked as a demonstration value. The sign-in page lists the
shared accounts and their password; `demo_admin` keeps a private password. A daily job erases the
database and seeds it again, so nothing entered there lasts ([Public
demonstration](operations.md#public-demonstration)). Use synthetic data only.

## Planned journeys

Nothing below works yet. Each journey names the [roadmap](roadmap.md) item that builds it; the
item's acceptance criteria decide the details, and this section is updated as items are built.

### Staff

#### 1. Set up species, sections, tests and reference intervals

Built: see [Species and breeds](#species-and-breeds),
[Sections, specimen types and units](#sections-specimen-types-and-units),
[The test catalog](#the-test-catalog) and [Reference intervals](#reference-intervals).

#### 2. Record specimens on an accession

Built: see [Receive an accession](#receive-an-accession) and
[Specimens on an accession](#specimens-on-an-accession).

#### 3. Order tests

Built: see [Order tests on specimens](#order-tests-on-specimens).

#### 4. Work a section's worklist and enter results

Built: see [Enter results](#enter-results).

#### 5. Review results

1. Holders of **Can review and release results** open **Review results**: complete orders whose
   values they neither entered nor changed, STAT first and then the longest waiting. **Waiting
   for: Any reviewer** shows every complete order.
2. Open an order: the animal, values, flags, intervals, the age each number was judged at, the
   comment, who entered the values and the history are on one page.
3. Choose **Accept the results**, which locks them, or **Return them to the entrant** with a
   reason, and **Save review**. The server refuses a reviewer who entered or changed a value, and a
   page left open while the values, comment, accession or specimen changed.
4. The entrant finds the order in **Returned results** (from **Result entry**), changes what is
   needed with a reason and marks it complete again; it waits for review again.

#### 6. Release a report

Built: see [Release a report](#release-a-report).

#### 7. Amend a released report

1. As a supervisor, open the accession and choose **Open amendment** in **Reports**. Confirm
   the number of the current report. Enter a reason that the client can read.
2. Select the result lines that need correction, change accession or animal details, or do both.
   Animal changes apply to this accession only. Include every line whose judgement changes,
   including on derived specimens. For a calculation, select the input you need to correct.
   The amendment includes every calculation that uses it. A species correction also requires
   the affected titres. Choose **Open amendment** to fix the selection and reason.
3. Follow each order link in **Reports**. An entrant uses **Enter results** to correct selected
   values with a reason. The earlier values stay in **History**. If a change to the animal or
   date already caused a new judgement, check it before continuing.
4. Choose **Mark complete**. Someone who has never entered or changed values for that order
   reviews it again (journey 5). If only report details changed, go straight to release.
5. Choose **Release report**. Check the report number, reason and list of changes before
   releasing the amendment. It stays preliminary if work remains. The earlier versions stay
   readable and each names the version that replaced it.

#### 8. Later staff journeys

**Planned**, each in the roadmap item named:

| Journey | Roadmap item |
| --- | --- |
| Record susceptibility results | [Antimicrobial susceptibility](roadmap.md#antimicrobial-susceptibility) |
| Receive herd serology with many animals | [Many animals on one accession](roadmap.md#many-animals-on-one-accession) |
| Set up a plate run, import the reader's file and accept the run | [Runs and plate layouts](roadmap.md#runs-and-plate-layouts), [Result file import with saved mappings](roadmap.md#result-file-import-with-saved-mappings) |
| Send a test to a referral laboratory and enter its results | [Referral to another laboratory](roadmap.md#referral-to-another-laboratory) |
| Issue the month's invoices and export them | [Invoices](roadmap.md#invoices), [Accounting export of issued invoices](roadmap.md#accounting-export-of-issued-invoices) |
| Record the notification of a reportable result | [Reportable conditions and notification records](roadmap.md#reportable-conditions-and-notification-records) |

### Clients

#### 9. Find and read a report

Built: see [What a portal account sees](#what-a-portal-account-sees).

#### 10. Get told a report is ready

Built. See [Report emails](#report-emails).

#### 11. Later client journeys

**Planned:** read and download invoices
([Invoices in the client portal](roadmap.md#invoices-in-the-client-portal)), and submit a request
with animals, specimens and tests, then print its requisition to send with the specimens
([Submission requests from the portal](roadmap.md#submission-requests-from-the-portal)).
