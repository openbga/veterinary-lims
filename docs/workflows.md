# OpenBGA Veterinary LIMS workflows

This guide follows a submission from the client's practice to the report the client reads. The
first part describes what the application does today: signing in, setting up a laboratory, client
organizations and portal access, species and breeds, sections, specimen types and units, the test
catalog, animals and groups, receiving accessions, code maps to external terminologies, recording specimens and their
condition on receipt, tracing derived specimens, announcements, account administration and the public demonstration.
[Planned journeys](#planned-journeys) follow, each marked **Planned** and linked to
the [roadmap](roadmap.md) item that builds it. The Help drawer on each staff and portal page lists
its fields, actions, permissions and messages. A demonstration installation uses synthetic
accounts and records.

Every journey works on a phone held in one hand: lists read as stacked rows, the main action of
each page sits in the thumb bar at the bottom, targets are at least 44 px, and nothing scrolls
sideways. Both light and dark themes are supported.

## Using the keyboard

Use Tab and Shift+Tab to move between controls. Where **Skip to main content** appears, press
Enter to move past navigation. Press Enter on **Help** to read the current page or form guide.
Press Escape inside the guide to return to Help.

In an open list, use the arrow keys and press Enter to select a value. In a searchable list,
type to narrow the choices first. Use the arrow keys to change the selection in a group of
radio buttons. Press Space to check or clear a checkbox.

If a save fails, read the message at the highlighted field or above the form. If a list
or calendar is open, Escape closes it first. With those closed, Escape closes a form dialog
if nothing has changed. With unsaved edits, choose **Keep editing** or **Discard changes**.

If a page or report is hard to use, contact your laboratory for assistance. The
[accessibility statement](https://openbga.github.io/veterinary-lims/accessibility.html)
covers the checks, limits and how to report an issue with an invented example.

## Roles

A person's role decides what the menu shows and what the server allows. An account holds one or
more roles. Client portal accounts belong to one organization and hold no role.

| Role | Group name | What it does today |
| --- | --- | --- |
| Administrator | `admin` | Sets up the laboratory (profile, security settings, announcements, scheduled jobs, the accession number prefix) and does the work of every other role |
| Laboratory supervisor | `supervisor` | Creates and changes client organizations, sites, contacts and portal access; keeps species and breeds; records animals and groups; receives, corrects and cancels accessions; records, decides and corrects specimens; keeps the rejection reasons; orders tests and cancels orders. Keeps reportable conditions and notification records |
| Client services | `client_services` | Creates and changes client organizations, sites, contacts and portal access; records animals and groups; receives, corrects and cancels accessions; records, decides and corrects specimens; orders tests and cancels orders; reads species |
| Technologist | `technologist` | Records animals and groups; records specimens and decides them on receipt; orders tests; reads client organizations, accessions, worklists, species and the laboratory profile |
| Pathologist | `pathologist` | Enters results, keeps personal text snippets and, with the review capability, signs out narratives, gross findings and case summaries entered by others. |
| Billing | `billing` | Publishes price lists, checks charges, records prices, manual charges and credits, and issues invoices and credit notes. Downloads accounting CSVs. Reads client organizations, animals, groups, accessions, worklists, species and the laboratory profile |

Capabilities are explicit permissions for steps that need a named person rather than a role. They
can be given to a person (with a last day) or to a role group in the admin console. This release
defines one. **Can review and release results** lets a person with a staff role and a current
[staff authorization](#staff-authorizations) review results others entered
([journey 5](#5-review-results)). The capability also permits releasing reports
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

### Choose your language

**Language** in the account menu sets the language of a person's own interface: English, Simplified
Chinese, Hindi, Spanish, Arabic, French, Bengali, Portuguese, Indonesian or Urdu, each named in its
own language. Saving returns to the dashboard (the portal's home for a client account) in that
language, at every workstation where they sign in; other people, and the sign-in page, stay in
English. The top bar, the navigation menu, the account and theme menus, the Help panel's controls,
the shared parts of forms, lists and notices, the order and filters of a record's History, what date fields, choice and file pickers and search boxes say (with the calendar's
months and weekdays), the controls and messages of the dialog a form opens in,
the word before a field's error, standard field error messages, the warning before an automatic
sign-out, the notice when what you were typing comes back after one, the notices when a display setting is
not saved or a request fails, the error pages, Change
password with the rule a new password must meet, the password reset pages for someone signed in, Email addresses, Two-factor authentication with its
pages, Confirm access, Sign out, Where you are signed in, Sign-in history,
Single sign-on, the two pages a sign-in can be held at (Choose a new password and Set up a second sign-in factor),
the pages where an assistant is connected, listed and ended, the staff Dashboard of every role with its Queue definitions, the Accessions and Specimens lists with their filters, a specimen's own page with its orders, lineage and History, the forms of received, derived and pooled specimens and Receipt decisions, Worklists with each section's worklist, Turnaround with Monthly turnaround, Pathology cases, Review results, Result entry with each section's list, Returned results, Critical results without a call, the Client organizations, Submission requests, Report deliveries, Send-outs, Referral laboratories, Holds, Affected reports, Runs and Control materials lists, an organization's own page with its animals, groups, sites, contacts, portal accounts and History, its timeline and the forms that add or change one, its sites, its contacts, its portal accounts' access, its groups, its animals and their identifiers, a group's own page with its History, an animal's own page with its identifiers, earlier results and History, an order's referral with its returned report and History and the forms that refer an order, record its shipment and its report, correct them and withdraw a report, an external identifier's own page with its History and the forms that add, correct and end one, Find by identifier, the External systems list, a system's own page with its History and the forms that add or change a system, the Species list, a species' own page with its tests, breeds and History and the forms that add or change a species or a breed, a request's own page with what arrived and its History, a referral laboratory's own page with its History and the form that adds or changes one, a hold's own page with its orders and History, the forms that place and lift a hold, the forms that add and change a control material, a run's own page with its controls, plate, positions, result files, holds and History, the forms that set up a run, add orders or a control to it, take one off it, enter its results by line, record its control values and accept or reject it, and the recipients of a report version opened from Affected reports are translated, and so are the client portal's home page, Requests with each
request's page and New request, Reports with each submission's page, Invoices and Preferences.
Email notices that a report is ready or amended, and about changes to how the account signs in,
arrive in that language too, and so do a sign-in code, a password reset link and the confirmation
of an added email address, although a code and a reset link are usually asked for from the English
sign-in pages. Choosing a new password from a reset link signs the person out, so the page after it
is in English. The requisition to print stays in English, and so does **Receive request**. The rest of each
page, its help, the laboratory's announcements and every record stay as they are. In Arabic and Urdu
the page mirrors, with the navigation menu on the right. Choosing English goes back.

### Connect an AI assistant

When the laboratory has turned on assistant access for their role or portal account, a person can
connect an AI assistant that acts as them. They start the connection in the assistant; the browser
opens **Connect an assistant**, which names the assistant and where the decision goes back to.
They confirm it is them and approve, or decline. The page lists the look-ups the laboratory allows
and the classes of fields they return. The assistant can then ask whom it acts for and look up the
records the person could open in the application, by the same rules: accessions, animals,
worklists, results and reports, the catalog and client organizations for staff, and their own
submissions and released reports for a portal account. **Assistant connections** in the account menu lists their connections and ends any of
them. Administrators choose who may connect and which assistants in Setup > Assistant access, end
anyone's connection with a reason, choose the groups of look-ups and the optional classes of
fields returned, and read and export every approval and call under
**Assistant activity**. [Assistant access](assistant-access.md)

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
6. Run `run_scheduled_jobs` every few minutes from the host's scheduler
   ([Scheduled jobs](operations.md#scheduled-jobs)). Local report exports need the scheduler
   for the first handoff, resends and retries. It also retries email notices and removes expired
   copies of kept typing. The **Scheduled jobs** page shows each job's last run.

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
   access (optional)**; after that day ends in the laboratory's time zone the account sends no
   new requests and sees only what it sent itself. Changing access that was saved before asks for
   a reason.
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

To find this animal's submissions, open **Accessions and earlier results** on its record.
Choose a **Component** and select **Apply** to show its released values. The accession number
opens the submission and the report number opens the source version.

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

## Test methods

All staff can read **Reference data** > **Method register**. Search by test name or code.
Filter by **In development**, **Approved** or **Retired**. For a test without a method,
start on its page under **Tests**.

1. A Laboratory supervisor or Administrator opens the test and chooses **Record a method**.
   Give it a name and a reference to the laboratory's procedure document. Save the method
   in development.
2. Choose **Add evidence**. Give the report reference, completion date and what the report
   shows. Attach supporting files now if needed. To replace a mistaken record, withdraw it
   with a reason while the method is in development and add the correction.
3. A different supervisor, Administrator or Pathologist opens the method, checks the evidence
   and chooses **Approve method**. Anyone who wrote or edited the method or recorded or
   withdrew evidence is excluded. Approval requires at least one current evidence record.
   The register records the account and the laboratory's date.
4. To replace an approved method, record its successor on the test. Orders continue to use
   the approved method while its successor is in development. Approval retires the old method
   and creates a new test revision. Earlier orders keep their original revision. If the test
   needs [official paperwork](#official-paperwork), confirm the form for the new revision
   before placing an order.
5. To fix a description, choose **Correct method** and give a reason. The history keeps
   the original text. To stop using a method, choose **Retire method** and give a reason.
   Retired methods, their evidence and their files remain on record.

Only supervisors and Administrators can withdraw a file, including after retirement. After
withdrawal only those roles can download it. Approval records the laboratory's own decision.
See [Introduce the method register](operations.md#introduce-the-method-register) for upgrades.

## Record a group

Client services staff, Technologists, Laboratory supervisors and Administrators can keep groups.
Every staff role can read them.

1. On the client’s page, check that the organization has an active site of kind **Farm, ranch
   or premises**. Under **Groups**, choose **Add group**.
2. Choose the premises, enter the group’s name and select its kind and one species. Add a
   production class if given. Choose **Create group** and check the permanent group number.
   If an active group of the organization at that premises already has the name (letter case
   and spacing aside), the form lists it and keeps what you typed: use that group, or tick
   **This is a different group: save anyway** and save again.
3. To change the register, open the group by its number and choose **Edit group**. Give a reason.
   Clear **Active** to stop offering it on new receipts. Its organization and number stay fixed.
   A new name, another premises or making the group active again is checked the same way.

On **Receive accession**, choose the group’s premises as **Collection premises**. Under
**Group at collection**, choose the group and enter the numbers in the group, affected and
dead as supplied. Leave an unknown count blank. Enter 0 when none were affected or none died.
A known group size must be positive. Neither count can exceed a known group size.

The group can be the only subject. An individual animal on the same submission has its own
record. Choose the group when recording a specimen for it. The specimen, its derived specimens
and their orders carry the group’s identity. The report gives the group details, counts and
results for that accession. Group results use no individual age, sex or breed.

A change to the group or premises leaves earlier receipts alone. Correct the counts on the
accession with a reason until a final report is released. A released copy keeps the counts it
printed. A client’s access still
depends on the submitting organization and submitting site.

## Catalog CSV files

Laboratory supervisors and Administrators can move the current catalog to another installation
under **Reference data**, **Catalog CSV files**. Each file covers one kind of record. The transfer
leaves earlier revisions, audit history, animals, accessions, results and reports where they are.

1. Choose **Export** for each kind you need, or **Starter** for a file with an invented row.
   Replace the example and its file source with your own. Keep the header, version, exact unit
   symbols and decimal places. The Help drawer for each import explains its columns.
2. At the destination, set up sections and choice lists with the same codes and check their
   meaning. Load species before breeds, then specimen types and units, tests with all their
   components, panels and reference intervals. Test and panel lists are JSON arrays in a cell.
3. Choose the import for that kind, select the UTF-8 **CSV file** and choose **Preview**.
   Review additions, changes and unchanged rows. Fix any refused lines and preview again.
   Omitted rows stay in the catalog. A test row must include its retired components too.
4. Give a **Reason for changes** when correcting records. Choose **Import file** within
   30 minutes. Each file saves all changes together or none. If a record or reference changed
   meanwhile, review the new preview before importing. The history keeps a checksum and counts.
   Keep the files you need.

Exports include retired records and ended intervals. A new active record can require an active
reference even if the original record kept a retired one. An interval in a component's former
unit cannot be added under its new unit. Never relabel limits to bypass a refusal. A withdrawn
interval and its replacement can share a first day. Preserve their occurrence numbers and order.
For a large export, follow the warning before downloading the complete file. Split only between
whole CSV records, copying the header to each part. Save each part separately and in order.

## Receive an accession

Client services, Laboratory supervisors and Administrators receive submissions under
**Accessioning**, **Accessions**. Every staff role reads them. [Portal access](#what-a-portal-account-sees)
depends on the submitter and any additional report recipients.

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
3. Choose a [group at collection](#record-a-group) or select individual animals. Under **Animals**, search the submitter's and the owner organization's animals by name, number
   or identifier. For an animal the laboratory does not have yet, choose **Add new animal** and give
   its organization, species, sex and, where known, name, breed, date of birth or estimated age and
   an identifier; **Remove** takes a row out. A new animal is numbered with the accession; an
   estimated age is the age on the collection date, and a practice's new patient takes the owner's
   name given above.
4. For any intended official work, [record the paperwork](#official-paperwork) for each
   animal and test first. Choose **Receive accession**. The accession is numbered at once, such as `26-000123` (the year
   of receipt in the laboratory's time zone and a sequence that starts again each year), and keeps a
   copy of each animal's species, breed, sex and age at collection: a later change to the animal
   does not change it.
5. On the accession's page, **Correct details** changes any detail except the number, the
   submitting organization and the subjects, with a reason. A group keeps its collection
   premises and the group details recorded at receipt; to change those, cancel the accession and
   receive it again. A corrected collection date works each animal's age again from what was
   copied on receipt. The collection premises offered are the
   submitter's and the stored owner's; to choose a premises of a new owner, save the owner first.
   **Cancel accession** cancels it with a reason; it keeps its number, which is
   never given again, and is not changed after.

Find accessions by number, client’s reference, a group’s name or number, or an animal’s name, number or
identifier, and filter by status, priority, organization (the submitter or the owner) and the days
received. Each change is recorded on the accession's page with the values before and after and the
reason; the licence number and the owner's name are recorded as changed, never shown. An
Administrator sets the number prefix (up to four letters, for new numbers only) with **Accession
numbers** on the list.

## Receive many animals

For one species, one accepted specimen per animal and the same tests on every specimen,
choose **Receive many animals** after selecting the organizations on **Receive accession**.
For separate decisions, deviations or different tests, use the ordinary receipt.

1. Set the receipt details, species, specimen type and coolant condition. Choose up to ten
   tests and confirm **Accepted for every specimen**. Each test needs an
   [approved method](#test-methods) or the entire receipt is refused.
2. Paste comma- or tab-separated rows into **Animal rows** or choose a UTF-8 **CSV file**.
   Include column names and up to 100 animals, with a maximum of 128 KiB. For example

   ```csv
   identifier,tube,name,sex,age
   AN-000123,,,,
   ,003,Hazel,female,2 years
   ```

   An identifier must match one active animal of the submitter or owner. A tube creates a
   new animal under the owner, or the submitter if no owner is named. Its reference belongs
   to this accession alone. Name, sex and age at collection are optional. For an existing
   animal they must agree with the register.
3. Select **Preview rows**. Check matches and correct refused lines in **Animal rows**.
   Preview again after changes. Within 15 minutes select **Receive accession** to save the
   entire list. If any row fails, nothing is received.
4. In **Results**, staff who enter results can choose a line under **Enter results by column**.
   Match each completed reading to the reference and specimen. Enter new values down the
   column and choose **Save results**. Blanks stay empty. A refused cell prevents every save
   in that column until corrected.
5. Complete each order and obtain independent review as usual. **Results by animal** on the
   report keeps the receipt order and references. Later or reassigned specimens appear separately.

## Record an existing pool

Client services staff, Technologists, Laboratory supervisors and Administrators can record an
externally identified pool on an accession, including one received from a list, until a final
report is released. After a preliminary report, a new pool's member list is fixed when saved.

1. Open the accession and choose **Record pool** in **Specimens**. Copy the **External pool
   identifier** as written; capitals, spaces and punctuation do not make another pool. Select
   **Member specimens** in the order supplied. Each must identify a different animal of the same
   species on this accession. A derived specimen keeps its parent.
2. Copy the pool's receipt details and recorded acceptance, including any deviation, and select
   **Record pool**. The pool gets its own specimen identifier. Check **Pool membership** on that
   specimen. Its external identifier stays fixed.
3. In **Tests**, a Laboratory supervisor or Administrator can enter the laboratory's **Pool member
   limit**. A blank excludes the test from new pool orders. Each order keeps the limit in force
   at the time, including each test in a panel.
4. Open the pool specimen to record orders. Enter and review the result once against that specimen.
   The report lists the ordered member references and shows the result under the pool. Individual
   results and rows from a many-animal receipt stay separate.

Before anyone saves a result on the pool or releases a report, Client services
staff, Laboratory supervisors and Administrators may choose **Correct pool membership** on the
specimen. Supply the corrected list and a reason. Every open order must allow the new list.
Earlier lists remain available with who changed them and when. A stale form requires another
check against the current records.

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

1. On the accession's page, under **Specimens**, choose **Add specimen**. Choose the animal or group and the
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

## Official paperwork

1. A Laboratory supervisor or Administrator opens a test and selects **Official test**.
   Enter **Form number**, **Form edition** and **Maximum time from draw to receipt**.
   Select any additional **Required fields**. The laboratory chooses these settings.
   A test needs an active section and a result line before its paperwork can be recorded.
2. At receipt, select or add the animals first. Choose **Add official form** for each animal
   and intended official test, including each official test in a panel. Select the animal and
   test revision. Check the form number and edition. Enter the **Form serial** printed on
   the individual copy and the **Draw date**. The laboratory counts local calendar days,
   including the last allowed day. Zero allows receipt only on the date of the draw.
3. Complete the fields the test requires. If the submitting organization owns the animal
   and the form asks for an owner, enter its printed name in **Owner's name**.
   Home premises can differ from collection premises. Record the veterinarian's accreditation
   separately from a general licence. Confirm the absence of markings only when the form
   says so. An incomplete or invalid form stops the entire receipt.
4. For a request after receipt, open **Official forms** on the accession and choose
   **Record official form**. Explain the request. To replace earlier details or confirm a
   newer test revision, select **Correct form** and give a reason. Receivers can expand
   **Form details** and read earlier entries. If a session limit interrupts receipt, add
   the animal and form rows again before saving.
5. [Order the tests](#order-tests-on-specimens) separately. Check the serial beside each
   test. Its draw date must match the specimen's collection date. A missing or changed
   form stops the whole order, including a panel or an order outside the catalog's rule.

A correction applies to future orders. Every existing order keeps its original form number,
edition and serial on later reports. Before result entry, cancel an order with a reason and
place it again to use a corrected serial. A cancelled official order still names the original
animal. Record a separate specimen for a different animal. The laboratory report displays
the identifiers only. It does not issue an official form.

## Legal cases and chain of custody

1. In **Accessions**, open the submission. Client services, Laboratory supervisors and
   Administrators can choose **Mark as legal case** and confirm the permanent designation.
2. In **Custody record**, those roles and Technologists can choose **Record transfer** for an
   existing specimen. Enter both parties, the time in the laboratory's time zone and the seal
   reference. The next transfer starts with the last recipient.
3. Review the details and sign with your password. Each signature needs a fresh password entry.
   The signature identifies the staff member recording the transfer. It does not authenticate
   either party.
4. To correct an entry, a staff member who can mark cases chooses **Correct transfer** in the
   history, changes the details, gives a reason and signs again. The new entry keeps its place
   between the same neighboring transfers. The signed original stays visible. When the name of
   the person who received one transfer and handed over the next is wrong in both, choose
   **Correct handover** on the first of them instead: one password entry signs a correction of
   each transfer with the same name and reason.
5. **Download PDF** gives the current record with every signature and correction. The application
   records who opened the record or downloaded the file. A cancelled accession cannot be
   marked. Any existing custody record stays available to read and download after cancellation.

The designation leaves retention, reporting and client access unchanged. Each received or
derived specimen has its own history. The laboratory decides when to use this record.

## Order tests on specimens

Client services, Technologists, Laboratory supervisors and Administrators order tests on an
accepted specimen (with or without a deviation) of an open accession; Client services, Laboratory
supervisors and Administrators cancel an order; every staff role reads orders and worklists.

Every test needs an [approved method](#test-methods), including each member of a panel.
A reason for ordering outside the catalog's rule covers only the species or specimen type.
If a method is missing, still in development or retired without an approved replacement,
the entire selection is refused. Ask a supervisor to check the method on the test's page.

1. On the accession's page, under **Orders**, choose **Order tests on** the specimen, or open the
   specimen and choose **Order tests**.
2. Tick the tests asked for. The boxes are the tests the catalog offers for the animal's species
   (every species when a test names none) that accept the specimen's type. A test already ordered
   on the specimen and not cancelled is not offered again.
3. To order another active test, choose it under **Other tests, outside the catalog's rule** and
   write the reason; the order keeps the reason for a supervisor to read.
4. Choose **Routine** or **STAT** and check **Asked for by**. For a new request after receipt,
   [record an add-on](#record-an-add-on-after-receipt). Otherwise choose the submitter or the
   laboratory and select **Order tests**.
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

### Record an add-on after receipt

1. Open the accepted specimen. Choose **Order tests** or **Order a panel** and select what the
   practice requested. Under **Asked for by**, choose **Add-on after receipt**.
2. In **Requested by**, name the person who asked. Set **Request channel** to **Telephone**,
   **Email** or **Portal message** and enter **Requested at** in laboratory time. The request
   must be after receipt and cannot be in the future.
3. Confirm you checked that enough specimen remains for all the selected tests. Choose
   **Order tests** or **Order panel**. Each order records your account and the time of the
   check. If other orders changed, review the request and check again.
4. Open a test in **Orders** to read its **Add-on request**. The request stays on the staff
   record even if you cancel the order. It does not appear on the report.

Release any open amendment before recording an add-on. Report or cancel new add-ons before
opening an amendment. An add-on after a final report, including an amended final report, returns
the accession to **Preliminary**. The previous version remains available. The next release must
be **Final** and names the report it replaces. If you cancel every new order, the accession
returns to its previous status without releasing a new version.

## Refer an order to another laboratory

1. A supervisor opens **Referral laboratories** and adds a code and name. A deadline is
   optional. Set the number of calendar days after shipment, or leave it blank. Changing this
   number changes the deadline on outstanding referrals. Retiring the laboratory prevents
   new referrals and keeps existing ones available.
2. Before results have been entered, Client services or a supervisor opens the order,
   chooses **Refer order** and selects an active laboratory. The order appears in
   **Send-outs**. Use **Record shipment** to enter its shipping date and tracking number.
3. On return, choose **Record report**. Enter the date received and the referral
   laboratory's accession number. Choose one file and confirm it belongs to this order.
   This ends the wait on the dashboard. Only staff can open that file.
4. Staff [enter results](#enter-results) on the original order. The reviewer can open the
   same report. The released copy names the performing laboratory beside the test.

A referral cannot be undone. To test in-house instead, cancel the order with a reason and order
the test again; the cancelled order keeps its referral history.

A correction needs a reason. **Replace report** keeps earlier versions. **Withdraw report**
lets a supervisor remove the current file from use until a replacement is recorded.
After replacement, check and save every previously entered line against the new report,
even when its value is unchanged. A reviewed order is locked. To replace the source of
released results, a supervisor opens an amendment covering all the order's lines.
Staff complete the order and a separate reviewer checks it again. Earlier releases stay intact.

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

**Requests waiting for receipt** on the Client services dashboard shows the oldest submission
and opens the list of requests that still need [receipt](#receive-a-portal-request).

Client services start the day from **Needs you now**: decide the specimens not decided yet
(oldest first; the part received before today has waited longest), record the specimens of
accessions that have none, and add a contact to active organizations that lack one. Under
**At risk**, open the deviations where the client is not recorded as consulted, call the client
and correct the specimen with what was agreed. **Received today** counts the day's accessions,
with the STAT part. The **Specimens** list under **Accessioning** gives every staff role the same
filters: decision, cancelled or not, received and decided dates, client consulted and the reason
for rejecting.

**Mail and fax not recorded** opens [Report deliveries](#report-recipients-and-delivery).
The count includes each version once if any current mail or fax copy still needs a record.
The dashboard shows the oldest such release.

**Referred, not shipped** opens orders that still lack a shipping date, oldest referral
first by default. **Referrals without results** appears once a referral laboratory has a deadline.
It opens shipped orders without a current report when the laboratory date has passed
the shipping date plus that number of calendar days. The longest wait starts at midnight
after the earliest due date. Both lists exclude cancelled work and respect your saved sort.

Technologists start from their dashboard's section rows: the section with STAT orders first,
then the one whose oldest order has waited longest. The count opens that section's worklist;
STAT, Overdue and Due today open the same orders filtered. **Specimens due for disposal**
shows the number of distinct specimens and the oldest first due day. Select it to open
[Specimen retention](#specimen-retention) with **Due for disposal** applied.

Supervisors start from the sections they lead (STAT and overdue first, and orders placed outside
the catalog's rule), then what is stuck at receipt. Under **How the laboratory is doing**, either
current receipt share opens the corresponding monthly table.

Administrators start from whether the laboratory's jobs and email are running: failed jobs and
notices open the Scheduled jobs page, and At risk says in words whether the scheduler runs.

Supervisors and administrators can open **Matches without a notification** under **At risk**.
The count includes overdue matches. **Overdue** opens just those past the laboratory's target.
The oldest review is the earliest matching review still waiting for a notification record.

Billing staff start with **Ready to invoice**. Select the **Charge lines** count to see unissued
lines that a final report made ready, or the **Bill-to organizations** count to see their current
payers. Check **Final with no charges** for accessions first finalized on or after the first price
list's effective date with no recorded charge except credits. Earlier work predates billing and
is not counted. Under **At risk**, open ready charges for inactive payers or
payers without an active contact who has the Billing responsibility. **Issued invoices and
credit notes** shows counts and signed amounts by type for this month through today and the
previous whole month. The months use the laboratory's local issue dates.

## Monthly laboratory indicators

As a supervisor or administrator, open **Laboratory indicators** from the supervisor dashboard.
The newest column covers this month through today. Scroll to compare the twelve full months
before it. Each line runs from oldest to newest. A dash and a gap mean there was no denominator.

1. Choose **Orders finished on time** and expand a section. All its rows use the accession's
   receipt month and orders with a numeric target. Open **Finished** to see each order with a
   known first completion, its target, due day and first completion, even if an amendment has
   since reopened it. **On time** lists those first completed by the due day.
   **Open past due (counted late)** lists open orders whose due day had passed on the day of
   counting. **Counted** adds these to **Finished**, and the share divides **On time** by it.
   **Open, not yet due** lists open orders still within their target. They stay outside the
   share until they finish or pass their due day. Once they finish, count a saved month again.
2. Check workload by month of receipt for accessions, current decision for received specimens
   and accepted review for orders. Cancelled orders and cancelled accessions are excluded.
   Receipt shares still include decisions on cancelled accessions. Select a rejection reason
   to see the specimens behind it.
3. Under **Amended reports**, compare amended versions with all versions released that month.
   Replaced versions still count. Choose a number for the versions.
4. A month marked **Preview** uses current records while it awaits its first scheduled count.
   Select a linked month to see the saved figures. If the lab corrected a holiday, for example,
   choose **Count again**, explain why and save. **Count history** keeps both counts and the
   records behind each one. The new count uses the records and settings at that time.

In a fresh demonstration, try the two earlier months with releases from the dairy's SOUTH
premises. Both contain a corrected report reference. The laboratory keeps its own indicator
targets and decides what follow-up the figures call for.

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
The Turnaround page calculates deadlines when opened, so changing a holiday, weekday or
target can change an earlier month's figures there. Its report counts only orders Complete or
Reviewed now as on time or late, so an order reopened by an amendment shows as open. Laboratory
indicators keep saved counts as they were, count an order by its first completion and count an
open order past its due day as late.

## Staff authorizations

Supervisors and administrators open **Staff authorizations** to see who may enter or review
results. Choose **New authorization**, the staff member and the work. Select a section or a
test, give the first day and an evidence reference, and choose **Save authorization**. The last
day is optional for a grant. Both dates count in the laboratory's time zone. For an official test,
also record **Proficiency certification** for that person and test with a last day.

A test grant follows the test if it moves. A section grant follows the section on the order.
The worklist still groups orders by the test's current section. A grant applies only while the
person has the required role and, for review, **Can review and release results**. Nobody can
review an order whose values they entered or changed.

**Ending soon** shows records ending from today through the notice period, including upcoming
records. **Edit notice period** changes the 30-day default for that filter and **Authorizations
ending** on the Laboratory supervisor dashboard. To end a grant immediately, open the person's
record, choose **Withdraw authorization** and give a reason. Check for other applicable grants.
To correct or renew a record, enter a new one. Withdraw an incorrect or overlapping record first.
Past decisions keep the evidence under which they were made.

## Enter results

Technologists, pathologists, laboratory supervisors and administrators need a current entry
grant for the order, including for comments, corrections, images and files, a necropsy case's
summary and completion.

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

### Record a susceptibility

A supervisor keeps the laboratory's breakpoints under **Reference data**, **Breakpoints**. First
add an **Organism group** for each set of organisms a breakpoint is kept for and list the
identifications it covers. Then add each breakpoint: the **Measure** (MIC or zone diameter), the
**Species**, the **Organism group**, the **Drug** from the panel's list, an optional **Body site**
(the type of the received specimen, such as urine), the **Susceptible limit**, an optional
**Resistant limit** and the category **Between the limits**, with the **Document** and **Edition**
it comes from. The product ships none. A breakpoint never changes: **End breakpoint** with a reason
and add the corrected one.

The panel is a test with a component of the kind **Susceptibility: MIC (µg/mL)** or
**Susceptibility: zone diameter (mm)**, whose list holds the panel's drugs. Order it on the
culture isolate.

1. Record the isolate's identification on its culture finding first. Without one identification,
   the values are saved with no interpretation and the reason.
2. On **Enter results**, type each drug's value as reported, such as `<=0.25`, `4` or `>32`. Leave
   a drug empty when it was not tested.
3. Save. Each value is interpreted with the breakpoint in use for the species, the isolate's
   organism group and the drug, a row for the isolate's body site before one for every site. A
   qualified value is interpreted only when every value it allows has the same category. The
   result keeps a copy of each breakpoint used.

Changing a value, or saving after the identification or the breakpoints change, needs a reason
and works every interpretation again. A released susceptibility is corrected through
[an amendment](#7-amend-a-released-report). An amendment that corrects the animal's species names
the susceptibility and works every interpretation again from the values as typed. When the
breakpoints or the identification have changed since a line was saved, **Enter results** says which
drugs would read differently before you save. The report prints a table per isolate with the drug,
value, interpretation and the breakpoint used. The fresh demonstration includes a **DEMO-AST** order
on a demonstration isolate, with invented breakpoints marked as demonstration values.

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
   A supervisor or administrator can **Withdraw file** with a reason. Adding, editing and
   withdrawing each need the person's current entry grant for the order. Staff can download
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
3. Select **Mark complete**. An independent member of the Pathologist role with **Can review
   and release results** checks the findings and chooses **Sign out and approve** with their
   password.
   A releaser can now issue a preliminary report while the summary is pending.
4. A result entrant with a current entry grant for the case's order chooses
   **Record summary**. Once the findings and linked results have independent approval, a
   pathologist with the review capability and a current review grant for that order chooses
   **Sign case summary**,
   checks the summary and results together and enters their password, and a code when their
   account has an authenticator app. Anyone who wrote or changed the summary, a covered result
   or an image on a covered order cannot sign, so a laboratory with one pathologist needs a
   second one to sign that pathologist's cases.
5. Check **Release report**. Each case needs a current signed summary for a final version.
   A change to the linked orders or their approvals requires fresh sign-out. Previous
   reports keep their original wording and files.

Staff can use **Record disposition** to record the supplied choice and date, including
after release and after the order or accession is cancelled. Choose **Cremation**,
**Disposal** or **Return**, or choose **Other** and describe it on one line, and a date from
receipt through today. The disposition and its history stay with staff and do not affect
release.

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
cases beyond it whose reviewed findings no released report includes yet. A report that shows
the case as pending does not clear it. Clear the hours to hide the alert.

### Check a calculated result

Enter the inputs and choose **Save results**. Each calculated line shows the formula, rounding
and the saved inputs with their revision numbers. **Waiting for** identifies a missing input.
When both are saved, the line shows **Not done** and a reason if either was not done, either has
a qualifier, the divisor is zero or the rounded answer exceeds 12 digits before the decimal point.

To correct a calculation, change its input and give the reason. Every calculation that uses that
input updates in the same save. Review the formula and inputs on **Review results**. The order's
history keeps each calculation even if the rounded value stayed the same. The demonstration's
**DEMO-CALC** order has an invented ratio to try.

## Compare earlier results

At entry and review, check **Earlier results** for up to three values per line, most recent
collection first. Each value names its specimen, collection date and source report. These are
read-only. You still enter and review the current order separately.

The specimen must come from an earlier collection day on another accession for the same
animal, submitting organization and submitting site. A submission without a site matches
only another without a site. The test component, kind of value and unit or choice list must
match. A derived specimen uses the collection day of the specimen it came from.

Only this laboratory's reviewed values in the latest release of each accession qualify.
That release can be preliminary, final or amended. An open amendment temporarily removes
the accession from comparisons. Lines left undone and tests performed elsewhere stay out.

## Set up a run

Technologists, pathologists and laboratory supervisors (and administrators) set up runs. Every staff
role reads them and downloads the run sheet.

1. Under **Accessioning**, open **Runs** and choose **New run**. Choose the test, the set-up day,
   the instrument as staff name it, the operator and the layout: numbered positions, or a 24, 48,
   96 or 384-well plate.
2. Keep **Gather the open orders of this test** to place its open orders on accepted specimens,
   STAT first and then the oldest received, up to the layout's places. Orders already on a run and
   orders sent to a referral laboratory are left out. Choose **Set up run**.
3. On the run, choose **Add orders** for orders placed since, and **Add control** to name a control
   and give its well (such as H12) or leave it for the first free one. Plate wells fill down each
   column: A1, B1 and on to H1, then A2.
4. Choose **Run sheet PDF** to print the plate and positions, or **Run sheet CSV** for a spreadsheet
   or the instrument's software.
5. Under **Enter results**, choose a line of the test and type each value in its well or position.
   **Save results** saves every value together through normal result entry, or none if one is
   refused. Without a current entry grant for the line's orders, the run opens instead and says
   why. Change a saved value, record a line not done and mark the order complete on the order
   itself.

To take an order or a control off a run, choose **Remove** on its row and give the reason. The run
keeps the position with who removed it, when and why; the order keeps its results and can go on
another run. Once runs are accepted (below), results saved while the order was on the run are
entered again before it is marked complete or reviewed, as after a rejection, and a complete order
with such results goes back in progress. A reviewed order stays on the run. A run's test, day,
instrument, operator and layout never change: set up another run
if one is wrong. If someone changes the run while a form is open, nothing is saved.

## Import a result file

Laboratory supervisors and administrators keep each test's mapping. Technologists, pathologists,
laboratory supervisors and administrators import files. Every staff role reads mappings and
imported files.

1. Under **Reference data**, open **Result file mappings** and choose **New mapping**, then the
   test. Give the separator and decimal mark of the instrument's text export, the row naming the
   columns, the heading of the column naming the specimen identifier or the well, and the layout:
   **Long** when each row gives one value and a column names the line, **Wide** when each row gives
   one specimen or well with a column for each line. Give each line's name in the file and choose
   **Save mapping**. A later change saves the next version and needs a reason.
2. On the run, under **Result files**, choose **Import result file**. Choose the CSV,
   tab-separated or Excel (XLSX) file and choose **Preview**. Nothing is saved yet. A run that is
   accepted or rejected takes no file.
3. Check each row. **Will set** values are saved as the line's first result, judged against the
   reference interval as entry by hand is. **Will enter again** values replace a value saved while
   the order was on a run that was not accepted, with the reason naming both runs, as the run's
   **Enter results** column does. **Refused** rows say why: a well or specimen not on the
   run, a control, a line not in the mapping, a line already entered, the wrong decimal mark, or a
   value result entry does not accept. Correct the file or the mapping and preview again, or enter
   that value on the order.
4. Choose **Import results**. The values are saved together with the original file, its SHA-256
   and the row of each value, or nothing is saved if the run, an order, the mapping or the file
   changed since the preview. The file's page lists each value it set and downloads the original.

The order's results show **From** the file and row beside each imported value until it is changed
by hand with a reason. Completion and review stay on each order.

An analyzer that sends results over ASTM, AU or HL7 v2 can reach the import through OpenBGA
Interface Engine, which writes each message as a delimited file. The
[Interface Engine guide](interface-engine.md) gives the channel settings, a tested example and the
matching mapping. The engine usually writes one file per specimen, and each is imported as above.

## Accept or reject a run

Laboratory supervisors (and administrators) keep the control materials. Technologists,
pathologists and laboratory supervisors record control values and decide runs.

1. Under **Runs**, open **Control materials** and choose **New control material**. Choose the test,
   then name the material and enter the lowest and highest value of each numeric line it has a range
   for. A value equal to either limit is within range. Changing a material later needs a reason.
2. On the run, choose **Add control** and pick the **Control material**. Then choose **Record
   control values** and type what each control read. Each value shows Within range, Outside range
   or No range set, and keeps the range it was judged against. Correcting a value needs a reason
   and keeps the earlier one. If the material's range for a line changes after its value was
   recorded, type the value again, with a reason, to judge it against the range now.
3. Someone other than the run's operator opens the run (the Technologist dashboard's **Runs waiting
   for acceptance** lists them) and chooses **Accept or reject run**. Accepting is refused while a
   control value with a range is missing or outside it, or an order on the run has a line without
   a result. Each control's latest value counts as it was judged when recorded: one outside its
   range stops acceptance even after that range is cleared, one recorded before its line had a
   range is recorded again first, and one within the range it was judged against stands. Until the
   run is accepted, its orders are left out of **Waiting for your review** and their review is
   refused.
4. To reject, give the reason. Every order comes off the run with that reason, and a complete order
   goes back in progress. Set up a new run: it gathers them again, and its **Enter results** column
   offers each value saved on the rejected run to type again, recording why. The new run is accepted
   only once those values are entered again, and the order is then marked complete and reviewed.
   An order removed from a run before its decision is treated the same way.

A decided run no longer changes, and an order on an accepted run stays on it: to repeat a result
after a review returns the order, change it on the order itself. The demonstration has an invented chemistry control material and a
chemistry run operated by the demonstration supervisor, waiting for acceptance.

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
   If you gave a critical value before it was corrected, select that earlier revision: its label
   shows when it was corrected, and the call time must come before then.
4. For another conversation, record another call. To fix an error, the caller with entry access
   or a supervisor can choose **Correct call**, make the correction and give a reason. Choose
   **Withdraw this call** for a whole record entered in error. The history keeps every version.

The list clears a result once a current call record names that revision. Removing the last such
link puts it back. A new critical revision appears even if its rounded value is unchanged. A call
about an earlier revision never clears a later one, but the log shows that the recipient was
given a value since corrected. The laboratory sets its own deadlines. Recording a call sends no
message and leaves review, release and reports unchanged.

## Record a notification

Only Laboratory supervisors and Administrators can use **Reportable conditions** and
**Notification records**. The laboratory decides which conditions belong on the list, what
action to take and which channel to use. Saving an entry sends nothing.

1. In **Reportable conditions**, choose **New condition** and select a test line. Enter the
   laboratory's code and name, list version, category, authority, target in elapsed minutes and
   source. Include the jurisdiction and date in the citation.
2. Enter an exact text, select one or more choices, or give one number per line with its qualifier.
   Choose **Publish condition**. An accepted review can now match this condition. Use **Revise
   condition** or **Retire condition** with a reason to change future matching.
3. Open **Notification records** and select **Pending** or **Overdue**. Check the reviewed
   value, list version and authority on the match. Time runs from the first matching review,
   including nights and weekends. A list change leaves pending matches in place.
4. After a notification has been made, choose **Record notification**. Enter the authority,
   person reached, person who notified them, time, channel, case class and follow-up. The system
   separately records your account and the time you save.
5. Use **Correct notification** to replace a mistaken entry or **Withdraw notification record**
   if the record does not belong here. Give the reason. Withdrawal restores the pending match
   with its original review time. Both actions leave all prior entries in history.

When an accession is cancelled, its matches become read-only under **Earlier review**.
A specimen marked as a demonstration can match only in the sealed demonstration.

## Hold results and find affected reports

Laboratory supervisors and administrators can place and lift holds. The laboratory decides
when to use them and keeps any nonconformance record separately.

1. In **Holds**, choose **New order hold** for specific orders of one accession. Search by
   accession number and select the orders. Choose **New test hold** to cover every order of
   a catalog test across all revisions, including orders placed later. Choose **New run hold**,
   or **Put run on hold** in the run's **Holds** panel, to cover the orders on one run, for
   example after a calibrator problem found once the run was accepted. An order taken off the run
   leaves the hold.
2. Give the first and last days and a reason. Both days count in the laboratory’s time zone.
   Add an external reference if useful. Choose **Create hold**.
3. On the Laboratory supervisor dashboard, open **Holds in force** under **At risk**.
   An order covered by several holds counts once. To end a hold, open its number, choose
   **Lift hold** and give a reason. Other holds on the same order still apply.
4. To check earlier releases, open **Affected reports** under **Holds**. Choose the test or
   the run and the release dates, then **Apply**. A run hold and the run's **Holds** panel link
   here with the run chosen. Open the recipient list for a version to see the
   submitter and additional recipients as recorded at release, even after revocation.
   Check the recorded dispatch separately for mail and fax.

A reviewer can find held orders under **Any reviewer**. Neither acceptance nor return is
available during a hold. A version that repeats a held result also waits, including an amendment.
Unrelated results can still appear on a preliminary version with the held order pending.
Staff can enter corrections and authorized readers can open earlier reports.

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
3. Earlier results start off for each version. To include them, choose **Preview with earlier
   results** and check the values under each test. **Remove earlier results** returns to the
   ordinary preview. This choice is unavailable with any additional recipient. If a source
   changes before release, check the new preview. The issued copy keeps the values as released.
4. Check **Additional report recipients** when shown. If the recipients change, review the new
   preview before releasing. Choose **Release report**. The version takes its number, such as `26-000123-R1`, and its PDF is
   made from what the page showed and kept with its checksum. It never changes. If a test is
   reviewed or returned, or a detail changes, while the page is open, nothing is released and the
   page shows the report as it reads now.
5. Each version's page shows what it reports, what it replaces and what replaced it. Every staff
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

Each release records [report emails](#report-emails) for eligible accounts and contacts.
The report stays released even if email delivery fails.

## Report recipients and delivery

Client services, Laboratory supervisors and Administrators can manage recipients and record
mail and fax deliveries. Releasing reports still requires **Can review and release results**.

1. On the accession, open **Reports**, then **Report recipients**. Choose **Add recipient**.
2. Select an active organization other than the submitter. You may name a site and a contact
   who serves it. For **Portal**, a named contact restricts access to accounts linked to that
   person. A site lets accounts limited to that site see the copy. Without a site, only accounts
   with access to the whole organization can see it.
3. For **Mail** or **Fax**, enter the full mailing address or fax number. Add an optional
   **Note**, for example who asked for the recipient. Save the recipient.
   This choice starts at the next release. Changing recipients alone does not release a version.
4. To stop sharing, choose **Recipient actions** and **Revoke recipient** or **Replace recipient**.
   Give the reason. The old recipient immediately loses access through this choice, including
   earlier copies. Other valid routes still work. Replacing or adding the same recipient again
   applies only to future releases.
5. Open **Report deliveries** and filter **Show** to **Mail and fax not recorded**. Choose
   **Delivery record** for the version. Verify the destination and send the copy outside the
   application. Choose **Record delivery**, enter the time or leave it blank for now, and
   confirm you sent it. The record keeps your account and the time. Record each copy once.
   After a revocation you can still record a copy sent before it, with that earlier time.

If a recipient's organization, site or contact is no longer available at release, the release
page marks it **No copy** with the reason. The version is released without that copy and the
confirmation names the recipient. Replace or revoke it to keep the list current.

## Specimen retention

Open **Accessioning** → **Specimen retention** as a Technologist, Laboratory supervisor or
Administrator. Search for the specimen ID, accession or last location reference. Each derived
specimen has its own entry. **Record location** adds a dated local reference to the history.

A supervisor or administrator opens **Retention classes**, selects a test and uses
**Set retention class** to enter the laboratory’s period in whole calendar days. A longer
positive period is optional. Each change creates a version and requires a reason.

**Needs review** lists records with no current schedule that a supervisor can review now. On a
specimen with a current final report, **Review retention** lets a supervisor confirm the
classes for all its noncancelled, reviewed orders. A two-period class needs an explicit
classification. The application never reads a classification from a result or flag. Final
release is day zero in the laboratory’s time zone. The first due day is that date plus the
longest applicable period.

A new report, a changed accession or specimen, or a new class version requires another review
of open entries. Records without eligible orders, a final report or a class stay unscheduled
and are not counted under **Needs review**. Their status names the reason instead: **Accession
cancelled**, **No eligible orders**, **Awaiting final report** or **No retention class**. The
due list includes the first due day and every later day until an outcome is recorded.

**Record disposal** records the date and time of a past event on a due record. The history
also shows who recorded it and when. A supervisor can **Correct location** or **Withdraw
disposal entry** with a reason. Withdrawing an incorrect entry preserves it and shows the
current schedule again if it still applies. No entry deletes a specimen or report.

## Price lists and charges

Only Billing staff and administrators can use these pages. Ordering and releasing reports
still require the usual roles and capabilities.

1. In **Price lists**, choose **New price list**. Check the local effective date. Enter the
   laboratory’s three-letter currency code carefully. Publishing the first list fixes it.
2. Enter amounts with up to two decimal places. Use zero for no charge. Leave a test or panel
   blank to flag new orders for pricing. A blank accession fee or STAT surcharge omits it.
   Enter each named fee on its own line, for example `Example courier = 4.50`.
3. Choose **Publish price list**. Each publication replaces the whole list for new orders on
   its effective date until another takes effect. The latest publication wins for the same
   date. New forms start with the last publication, which may have a future date. Check all
   amounts and give a reason for a revision. Earlier orders keep their original prices.
   When a later-dated list is already published, the form and the confirmation say when it
   takes effect. A list dated earlier applies to new orders only until then.
4. Open **Charges** and choose **Missing price**. Open an accession and choose **Assign price**
   on the line. Supply the amount and reason. An unpriced order can proceed through release.
   An older order placed before this feature was installed has no automatic line.
5. For a named fee, manual charge or credit, use **Accession charges** on the accession, then
   **Add charge or credit**. Give a reason. A named fee takes its current price. For other
   lines enter a description and amount. Enter credits as positive amounts to subtract. A
   credit cannot exceed the accession’s priced total.
   To change the organization, ask Client services to correct **Bill to** on the accession.
   The change applies to active, unissued lines. Prices stay fixed and history keeps earlier assignments.

A panel has one charge until its last member is cancelled. A single cancellation reverses
that test’s charge. The first active order and first active STAT order determine the optional
fees. Cancelling the last eligible order reverses the corresponding fee. Cancelling the
accession reverses all active lines. Referrals and add-ons carry no separate surcharge.

**Ready to invoice** means a final report covers the work, including an amended final.
A preliminary release leaves new charges waiting. A later add-on leaves earlier ready lines
alone. A manual entry on a completed accession or a price supplied after its covering final
becomes ready when recorded.

## Invoices and credit notes

1. In **Invoices**, choose **New invoice**. Select the bill-to organization and the first and
   last laboratory days when charges became ready. Both dates count. The last day can be today
   at the latest.
2. Choose **Preview invoice**. Check the laboratory, payer, period and every line. The preview
   includes zero prices and subtracts manual credits. Missing prices stay in **Charges**.
   You can issue a zero total. A negative total is refused: include the charges the credits
   offset, or issue a credit note from the invoice that billed the work.
3. Choose **Issue invoice** to keep the numbered document and PDF. If the set of charges or
   the parties changed, preview again. Overlapping periods pick up only unissued lines.
4. Open an invoice number to **Download PDF**. Each download leaves an access record.
   Eligible billing contacts can also [download the issued PDF](#download-invoices-and-credit-notes)
   in the portal. Issue sends no email. The laboratory handles payments and statements separately.
5. To reduce an issued amount, open the invoice and select **Issue credit note**. Enter a
   positive amount for each affected line and give a reason suitable for printing. Leave
   unaffected lines blank. The note can cover part or all of the amount left on each line,
   up to the invoice total after manual credits and earlier notes. An invoice at zero or
   below takes no further credit. The note has its own number and PDF. The original never changes.

## Accounting export

1. In **Invoices**, choose **Export accounting CSV**.
2. Enter **Issued from** and **Issued through** and choose **Check period**. Both laboratory
   issue dates count. The CSV includes all payers in those dates.
3. Choose **Download CSV**. The file has one row per issued invoice or credit note line. For
   an empty period, it contains the column headers. The download leaves an audit record.

See the [accounting CSV columns](accounting-csv.md) for import and reconciliation.

## Manage local report exports

Only Administrators can use **Setup → Export outbox**. A local handoff makes files available
there. It sends no message and gives no evidence that someone outside the laboratory received
a report.

1. Open **Targets** and choose **New target**. Give it a permanent **Target code** and the
   **Code system** name used in **Code maps**. Select **Enable local handoff** and then
   **Create target**. Leave the box clear to save the setup without queuing reports.
2. Each new release queues one **Report JSON** dispatch per enabled target. Earlier reports
   stay out of the queue. Demonstration releases never enter it. In **Dispatches**, search by
   report number or target code and open the dispatch.
3. When **Hand off report exports** runs in **Scheduled jobs**, a successful dispatch reads
   **Handed off locally**. Use **Download JSON** for the report and **Download code maps** for
   the test and component codes as mapped on the release day. Missing mappings are marked
   explicitly. Both downloads are recorded.
4. For **Waiting**, check **Next attempt** and **Last error**. Automatic retries end at
   **Failed** after eight failed attempts. After a failure or handoff, use **Resend export** on
   the latest dispatch and give a reason. A replaced version is marked. Check its number before
   confirming. The resend uses the same files, including any missing mappings.

To disable a target or change its code system, open the target, choose **Edit** and give a
reason. A change starts a new revision. Waiting dispatches for the old revision stop at their
next check, and the old revision no longer accepts resends. Prior receipts remain available.

## What a portal account sees

A portal account signs in at the same page and lands on the portal home. Its first panel, **Your work
at the laboratory**, counts the **new reports** (current versions released in the last 30 days
that the account has yet to download) and what is **at the laboratory** (excluding cancelled,
final and completed amended submissions). Each count opens the Reports list filtered to it. Below, it shows the
organization's details, the sites and contacts that the account's access allows, and the
laboratory's name, address and contact details. The account cannot change any of it; it asks the
laboratory. An account with no access set, or after its last day, sees no sites and only the
contacts who serve the whole organization. Staff-only notes and site instructions are never
shown. The portal has a top navigation bar and no sidebar.

**Reports** lists the submissions the laboratory received from the organization that the account may
see (all of them with access to the whole organization, or those sent from its sites), newest
first, each with its number, client reference, animals, receipt date, status and
current report, which opens in one tap. Search by client reference, the accession number or an
animal. Tap an accession to see the versions you can read, the current one first and the others
marked as replaced. A report marked **Amended** explains the correction and names the version it
replaces. Until release you still see the old reference, animal details and dates, even in search.
Choose **PDF** on its row, or open **Actions** and choose **JSON** or **CSV**.
Each download is recorded.
Downloading the current version in any format clears it from **New reports** for your account.
An account without current access sees no accessions.

### Submit a request

1. On the portal home, select **New request**. Give the collection date and, if available,
   a reference. With access to listed sites, choose one of them as the submitting site; with
   access to the whole organization the site is optional.
2. Give an animal name or identifier, choose the species and enter the specimen details. Select
   **Show tests and panels** and choose from the current offering. Add specimens or animals as needed.
3. Select **Submit request** once. Open **Print requisition** for the original PDF. The QR code
   contains only the request number. Submission creates no animal, accession, specimen or order.

Sending a request needs portal access in force. After its last day or a reset, New request is
not offered and the page is refused. Ask the laboratory for access.

**Requests not yet received** opens the waiting list. **Requests** includes received requests
too. You can always read your own requests for your current organization. Other requests require
access to the whole organization or to the request's active site. The accession link depends on
your current access to the accession itself.

### Receive a portal request

1. In **Submission requests**, search by the requisition number. Open the request and select
   **Receive request**. Client services, Laboratory supervisors and Administrators can do this.
2. Compare the original with what arrived. For each animal, search the submitting organization's
   records and choose a match or record a new animal. Update the actual details as needed.
3. Give a **Reason for differences** if anything changed, then select **Receive request**.
   This opens one accession with specimens awaiting decisions. The original request stays as
   submitted. The accession links back to the request for the requested tests and panels.
   Staff make receipt decisions and place orders separately.

The list and home counts also include versions shared with your organization through
[portal delivery](#report-recipients-and-delivery). The list marks these **Shared with you**.
The submitter’s reference, dates, animals and status come from the latest version shared with
you. A change of access takes effect on the next request, including for a download link already
open.

## Download invoices and credit notes

For staff setting up access, check **Billing** under the contact's **Responsibilities**.
On the organization's page choose **Set access** for the account. Select that person as
**Linked contact** and choose **The whole organization**. The organization, account and
contact must all be active. The contact's **Sites served** describe their work. An account
limited to **Listed sites only** cannot open a document that may cover multiple sites.

1. On **Home**, choose **New invoices** to find invoices and credit notes this account has
   never downloaded, including older ones. Choose **Invoices** to see all documents issued
   to your organization as payer, even when another organization submitted the work.
2. Search by document number. An invoice number also finds its credit notes. Use **Type**
   to choose only invoices or only credit notes. Under **More filters**, set either or
   both issue dates. Select **Apply**.
3. Select a document number to download its original PDF. Each download leaves an access
   record. Refresh the page to see the updated count. Another account's count stays the same.

The invoice keeps its issued total. A later credit note has its own PDF and negative amount.
Contact the laboratory about payment or a correction.

## Report emails

For each preliminary, final or amended version you can read at release, including as an
additional recipient, the laboratory can email you its name, the accession number and a link
to the submission in the portal. Notices for the submitter may include the client reference,
sent as the laboratory recorded it. The laboratory leaves it out for additional recipients,
even when the address is shared. Sign in to open the PDF. The message says when a report was
amended. It adds no correction reason, results, animal names, owner names or PDF.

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

On a fresh demonstration, the supervisor's **Notification records** include two invented
conditions, one with a prior notification recorded. Both use invented demonstration values.

## Planned journeys

Nothing below works yet. Each journey names the [roadmap](roadmap.md) item that builds it; the
item's acceptance criteria decide the details, and this section is updated as items are built.

### Staff

#### 1. Set up species, sections, tests and reference intervals

Built: see [Species and breeds](#species-and-breeds),
[Sections, specimen types and units](#sections-specimen-types-and-units),
[The test catalog](#the-test-catalog), [Test methods](#test-methods) and
[Reference intervals](#reference-intervals).

#### 2. Record specimens on an accession

Built: see [Receive an accession](#receive-an-accession) and
[Specimens on an accession](#specimens-on-an-accession).

#### 3. Order tests

Built: see [Order tests on specimens](#order-tests-on-specimens).

#### 4. Work a section's worklist and enter results

Built: see [Enter results](#enter-results).

#### 5. Review results

1. Holders of **Can review and release results** open **Review results**. It shows complete
   orders they are authorized to review whose values they neither entered nor changed, STAT
   first and then the longest waiting. **Waiting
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

If the amendment was opened in error and nothing has been corrected under it yet, a supervisor
chooses **Withdraw amendment** in **Reports** instead and gives a reason. The released report stays
current, each reopened order is reviewed again as reported, and the withdrawal is listed in
**Reports** and in each order's **History**. After a correction, finish and release the amendment.

#### 8. Later staff journeys

Billing staff and administrators can [export the month's invoices and credit notes](#accounting-export).

**Planned**, each in the roadmap item named:

| Journey | Roadmap item |
| --- | --- |
| Import a plate reader's file into a run | [Result file import with saved mappings](roadmap.md#result-file-import-with-saved-mappings) |

### Clients

#### 9. Find and read a report

Built: see [What a portal account sees](#what-a-portal-account-sees).

#### 10. Get told a report is ready

Built. See [Report emails](#report-emails).

#### 11. Download an invoice

See [Download invoices and credit notes](#download-invoices-and-credit-notes).

#### 12. Later client journeys

[Submit a request](#submit-a-request) and print its requisition.
