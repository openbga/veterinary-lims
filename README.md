# OpenBGA Veterinary LIMS: free, open-source laboratory information management for veterinary diagnostic laboratories

[![Checks](https://github.com/openbga/veterinary-lims/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/openbga/veterinary-lims/actions/workflows/checks.yml)

OpenBGA Veterinary LIMS is a free, open-source laboratory information management system for
veterinary diagnostic laboratories. It is built to take a submission from a client for one animal,
several animals or a group, through specimens, tests by laboratory section, results, independent
review and a versioned report that the client reads in a portal, with species mattering at every
step. Each deployment serves one laboratory.

The project is at its first milestone: the frame that this work builds on, the laboratory's
species and breeds, sections, specimen types and units, animals with their identifiers, the test
catalog with its method register and reference intervals, accessions received with their animals, code maps to external terminologies,
specimens decided on receipt, the specimens made from them, tests and panels ordered on either
with each section's worklist, identifiers from other systems on accessions, animals and specimens, the
specimens' labels and scanning, results entered against species reference intervals and reviewed
independently, and preliminary and final report versions released with their PDFs. See the
[product scope](docs/product.md) and the [roadmap](docs/roadmap.md).

[Project site](https://openbga.github.io/veterinary-lims/) · [Try the public demo](https://openbga-veterinary-lims.onrender.com/) · [Deployment guide](#deploy-to-render) · [Roadmap](docs/roadmap.md)

## What you can do today

| Area | Features |
| --- | --- |
| Client organizations | Keep the practices, producers, animal owners, agencies and other clients the laboratory serves, with parent organizations, sites, contacts and an account owner. Search and filter the list, and read a timeline of every change to an organization. |
| Species and breeds | Keep the laboratory's species, each with a short code that never changes, a common and scientific name, a taxonomic group and whether animals of it can be castrated or spayed, and each species' breeds. Setup loads seventeen common species; retired ones stay on records and are not offered for new ones. |
| Sections, specimen types and units | Keep the laboratory's sections with a lead supervisor, the specimen types it receives with their container, coolant and whether they can be divided, and the units its results are reported in, with the symbol printed exactly as written and an optional UCUM code. Codes never change; retired records stay on the records that use them. |
| Animals | Record each animal under the client organization whose patient or stock it is, numbered `AN-000123`, with its species, breed, sex, date of birth or estimated age, colour and markings and, for a practice's patient, the owner's name. Give it any number of identifiers exactly as written (microchip, official animal identification number, ear tags, tattoo, brand, registration number, the client's own); find an animal by name, number or identifier; a duplicate identifier within an organization asks for confirmation. |
| Test catalog | Keep the tests the laboratory offers: section, the species each is offered for, the specimen types it accepts, a turnaround target and a note for submitters, and the components its result reports (numeric with a unit and decimal places, a choice from the laboratory's lists, text or a titre) in print order. Each saved change is kept as a revision that never changes. |
| Method register | Track each test's method, evidence files, approval date and approver. Every new order requires an approved method for each test, including panel members. Existing installations need to [record and approve methods when upgrading](docs/operations.md#introduce-the-method-register). |
| Accessions | Receive a submission and number it at once (`26-000123`, a yearly sequence with an optional prefix), with the submitting organization, site and veterinarian, the owner or producer, who pays, the collection premises (a farm, ranch or premises site with its premises identification number, checked with its check character, and location identifier), the client's reference, the purpose of testing, the collection date, when, how and by whom it came, routine or STAT, and the clinical history. Choose its animals or record new ones on the same page; the accession keeps each animal's species, breed, sex and age at collection. Search and filter the list, correct details with a reason, and cancel with a reason; a number is never given twice. |
| Code maps | Link the laboratory's species, breeds, specimen types, tests, test components, units and result choices to codes in external code systems the laboratory names, with display text, release and the days each map is in use. A record has at most one map in a system on any day; maps are ended, never deleted; a CSV import previews every row and adds all or none; a list shows what is not yet mapped. The product ships no codes of any external system. |
| Reference intervals | Keep reference intervals for numeric components by species and, where the laboratory has them, by sex, age range and breed, with limits kept as typed, the source and the days in use. The most specific interval applies, equal matches are refused, and a preview shows which interval applies to an animal. The product ships none; the demonstration's are invented and marked. |
| Specimens | Record each specimen of an accession's animals with its type, number of containers and own collection date where it differs, identified from the accession number (`26-000123-1`) and never reused. Record the coolant as found and container problems on arrival, and decide each: accepted, accepted with a deviation (the client's consultation and a statement for the report naming the results it may affect), or rejected with a reason from the laboratory's list and a note. Corrections need a reason and keep every earlier value. The Specimens list filters received specimens by decision, dates, client consultation and rejection reason |
| Derived specimens | Trace an aliquot, tissue cassette, block, slide, culture isolate or nucleic acid extract to the specimen it came from. Each has its own identifier, type, date made and test orders. |
| Ordered tests and worklists | Order tests from the catalog on an accepted specimen, one by one or as a panel the laboratory keeps (its tests ordered at once, each showing the panel it came from): the form offers the tests the catalog offers for the animal's species that accept the specimen's type, and other active tests with a reason kept for a supervisor. This reason cannot replace method approval. Each order is routine or STAT, records who asked (the submitter or the laboratory) and keeps the test's revision; it is cancelled with a reason before results. Each section's worklist lists its open orders, STAT first, with the accession, animal, specimen and days since receipt, on a phone or a desktop. |
| Identifiers from other systems | Record the numbers other systems give an accession, animal or specimen (a practice's visit or requisition number, a referral laboratory's accession number, a state record number), each with its system and scheme from the laboratory's list, as written without surrounding spaces, and held by one record of each kind per system at a time. Correct or end one with a reason; find records by them from the Accessions and Animals lists or the External identifiers page. |
| Specimen labels | Print an accession's specimen labels as a PDF at the laboratory's label size, each with the identifier as text, as a Code 128 barcode and as a QR code (the identifier only), the animal's name and number and the specimen type; reprint with a number of copies, with every print recorded. Open a specimen from the Scan page with a keyboard-wedge scanner, by typing, or with a phone's camera where the browser can read codes. |
| Dashboards | One dashboard per role, chosen under the title by a person with several roles. Each count opens its list with the same filters and equals what the list shows. The Client services dashboard shows specimens not decided yet, accessions with no specimen, organizations without a contact, deviations where the client was not consulted, and accessions received today. The Technologist dashboard has a row for each section with open orders, with its STAT, overdue and due-today parts. The [Pathologist dashboard](docs/workflows.md#assign-and-find-pathology-cases) shows your assigned cases, unassigned work and cases waiting on another section. The Administrator dashboard shows failed scheduled jobs and email notices, the announcements showing now, and whether the scheduler runs. The Laboratory supervisor dashboard shows the sections the person leads, specimens stuck at receipt and monthly receipt outcomes. |
| Turnaround | Find orders due today or overdue in each section from the dashboard. Supervisors set working days, holidays and business-day targets by test. Staff can see completion counts by test and receipt month. |
| Titres | Record a reported dilution with any `<` or `>` and keep its exact reciprocal. Review and reports show the dilution and the interpretation from the laboratory's species cutoffs, or why the value has no interpretation. Each order keeps its dilution series and cutoffs. |
| Results | Enter results on an order from a section's list or the accession's page: a number kept exactly as typed with an optional `<` or `>`, a value from a list, or text, and "not done" with a reason; a comment on the order. Numbers are flagged low or high against the reference interval for the animal's species, sex, breed and age on the collection day, which the result keeps; changes need a reason and keep the earlier value; the entrant marks the order complete. |
| Independent review | Holders of the capability Can review and release results review complete orders others entered: values, flags, intervals, comment and history on one page. Accept them, which locks the results, or return them to the entrant with a reason; nobody reviews an order whose values they entered or changed, and each review records who and when. |
| Reports | Release an accession's report in numbered versions (`26-000123-R1`): preliminary while a test is pending, final once every test is reviewed or cancelled and every specimen decided, each naming the versions it replaces. A version is a frozen copy and a PDF with their SHA-256 checksums and never changes; staff read and download every version from the accession, and the Accessions list finds accessions with reviewed tests not yet released. |
| Reports in the client portal | Portal accounts see their organization’s submissions within their site access, with number, client reference, animals, date received and status. They can open all released versions of those reports and individual versions shared by another organization through the laboratory. Each download leaves an access record. |
| Report recipients and delivery | Staff can name an additional organization, site or contact for future releases and revoke sharing immediately. They send mail and fax outside the application, then record each copy. The Client services dashboard links to the outstanding versions. |
| Report emails | Each release can send one portal link per address to eligible portal accounts, including additional recipients, and the submitter’s Results and reports contacts for the organization or submitting site. Messages omit results and PDFs. Shared copies also omit the client reference. Portal accounts can turn their emails off in Preferences. |
| Client portal | Give a client's people portal accounts that see the whole organization or only listed sites, until an optional last day. The portal home counts the new reports and the work still at the laboratory, then shows the organization, the sites and contacts the account may see, and the laboratory. |
| Laboratory setup | Keep the laboratory profile: address, logo, certificates as recorded, laboratory director, and security and privacy contacts. Publish announcements for staff, clients and the sign-in page. State the laboratory's record retention. |
| Accounts and security | Staff roles (Administrator, Laboratory supervisor, Technologist, Pathologist, Client services, Billing) and explicit capabilities with end dates. Authenticator apps and recovery codes, a laboratory rule for who must have a second factor, optional single sign-on for staff through the laboratory's OpenID Connect provider, session limits, sign-in history, a list of where an account is signed in, deactivation records, and a password rule that refuses common passwords and any password a superuser marked as compromised. |
| Records and history | Attributed change history that the database refuses to alter, access records for sensitive reads, and files stored in the database with content inspection. |
| Operation | Scheduled jobs and an email outbox with retries, per-page help in the application, What's new, phone layouts in light and dark themes, and a resettable public demonstration with synthetic data. |

## Hosted demo

The public demo has example records for a reference laboratory. Its sign-in page lists shared
accounts and a password. Choose `demo_client_services` to work with the client organizations or
`demo_client` to see a companion-animal hospital's portal. Use synthetic data only. The demo
resets daily. [Open the demo](https://openbga-veterinary-lims.onrender.com/)

## Try it with Docker

With Docker Compose installed, run these commands in Bash or Zsh. The application and
PostgreSQL listen on your machine's loopback interface. This configuration is for evaluation.

```sh
git clone --branch main https://github.com/openbga/veterinary-lims.git
cd veterinary-lims
docker compose --profile app up --build --wait
# Type a password of at least 15 characters, not a common or predictable one, and press Enter.
read -rs DEMO_PASSWORD
export DEMO_PASSWORD
docker compose --profile app exec -e DEMO_PASSWORD web python manage.py seed_demo
unset DEMO_PASSWORD
```

Open <http://127.0.0.1:8000> and sign in with the password you chose. The seed creates the
following accounts. Running it again preserves their passwords and records.

| Account | Where to start |
| --- | --- |
| `demo_admin` | Laboratory profile, security settings, announcements, scheduled jobs and the admin console |
| `demo_supervisor` | Client organizations, sites, contacts and portal access; species, breeds and animals |
| `demo_client_services` | Client organizations, sites, contacts and portal access; animals |
| `demo_technologist` | Animals; reads client organizations and the laboratory profile |
| `demo_pathologist` | Open **Your cases** for the assigned `DEMO-CASE` order or **Cases nobody has taken** for the unassigned `DEMO-NARR` order |
| `demo_billing` | Reads client organizations and the laboratory profile |
| `demo_client` | Portal of Example Companion Animal Hospital, whole organization |
| `demo_client_farm` | Portal of Example Dairy Farm, one premises only, until a last day about three months ahead |

The example client organizations also include a practice group with a member clinic, a state
agency, an animal owner and an inactive former client, and a few animals with their identifiers. Stop the trial with
`docker compose --profile app down`. Its database stays in a named volume.

## Local development

The default branch is `develop`. Use it for pull requests. Deploy from `main`. The public
demo previews `develop` ([Public demonstration](docs/operations.md#public-demonstration)).

Install Python 3.14, uv and PostgreSQL 17, or run PostgreSQL with the included Compose file.
From a clone of the repository:

```sh
uv sync --frozen
docker compose up --wait db
export DEBUG=true
export DATABASE_URL=postgresql://veterinary_lims:veterinary_lims@127.0.0.1:55432/veterinary_lims
uv run python manage.py migrate
uv run python manage.py collectstatic --noinput
uv run python manage.py runserver 127.0.0.1:8000
```

To load the same synthetic records, export a private `DEMO_PASSWORD` in a second terminal with
the same development settings, then run `uv run python manage.py seed_demo`. For a blank
laboratory, follow the setup below instead. Test commands are in the
[contributor guide](CONTRIBUTING.md#verify-your-change).

## Set up your laboratory

On a fresh PostgreSQL database, export the deployment settings from your secret manager or
process environment. Set `DEBUG=false`, a random `SECRET_KEY`, `DATABASE_URL`, `TIME_ZONE`
and your HTTPS host and origin. See [.env.example](.env.example) for setting names. Django
reads environment variables directly. Run these commands with the application's Python:

```sh
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py setup_lab --lab-name "Your Lab Name" \
  --admin-username owner --admin-email owner@yourlab.example
```

The command prompts privately for the first administrator's password, which needs at least 15
characters and must not be a common or predictable password. For unattended setup, supply
`SETUP_ADMIN_PASSWORD` in the environment. The command also loads a starter list of common species
by name; running it again adds only starters missing by code and by name, so a species you retired
or keep under your own code does not come back. Sign in at `/accounts/login/` and open
**Accounts & roles** to create staff accounts. An administrator creates each account. Each account
can enrol an authenticator app, and **Security settings** chooses which accounts must have one.
Roles are Administrator, Laboratory supervisor, Technologist, Pathologist, Client services and
Billing; **Workflows** lists what each does.

Under **Setup**, enter your laboratory profile and set the security settings. Under **Reference
data**, check the starter species, retire those you never receive and add your breeds. Add client
organizations, sites and contacts, then grant portal access to the appropriate organization or
sites. The help icon on each page explains its fields and permissions.

## Deploy to Render

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/openbga/veterinary-lims/tree/main)

The [Blueprint](render.yaml) creates a paid Docker web service and PostgreSQL 17 database.
Review the estimate in your own Render account before creating them. It generates the secret
key, connects the database, collects static assets during the build and runs migrations before
deploying. Automatic deploys are off. In the web service shell, run the `setup_lab` command
above to create the first administrator.

Render's assigned HTTPS hostname is configured automatically. For a custom domain, set
`ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. Configure SMTP to enable password-reset and sign-in
email. Run `python manage.py run_scheduled_jobs` every few minutes, for example from a Render
cron job ([Scheduled jobs](docs/operations.md#scheduled-jobs)). The scheduler handles the
first local handoff of each report export and all retries. It also retries email notices and
removes expired copies of kept typing. The process and database health endpoints
are `/health/` and `/ready/`. Back up PostgreSQL and test a restore before storing laboratory
records. For the separate, destructive demo reset
job, see [Public demonstration](docs/operations.md#public-demonstration).

## Documentation

| Guide | Contents |
| --- | --- |
| [Product scope](docs/product.md) | Who the product is for, the records it is built around, species handling, roles and the first version's scope |
| [Workflows](docs/workflows.md) | Staff and client journeys the application supports today, then the planned ones |
| [Roadmap](docs/roadmap.md) | What is built, the next items in order with acceptance criteria, and later work |
| [Operations](docs/operations.md) | Hosting, backups, restore, mail and public demos |
| [Safeguards reference](docs/safeguards.md) | What the application records or enforces for sign-in, sessions, access and history, and what stays with the laboratory and its host |
| [Architecture](docs/architecture.md) | Application boundaries, storage and integrity |
| [UI standards](docs/ui-standards.md) | Interface conventions and phone support |

## Contributing

See the [contributor guide](CONTRIBUTING.md) and [Code of Conduct](CODE_OF_CONDUCT.md).
Please report vulnerabilities privately using the [security policy](SECURITY.md), which also
describes which checks run and when.

## Project and support


OpenBGA Veterinary LIMS is part of [OpenBGA](https://github.com/openbga) and an open-source project of [BGASoft](https://bgasoft.com), a laboratory software company.

**Community use.** The software is provided as is under the AGPL-3.0-only licence. The project does not include a support commitment: issues and pull requests are welcome and are answered on a best-effort basis.

**Enterprise support.** BGASoft offers paid support and services for organizations that run this software. Are you looking for support? Contact [bgasoft.com](https://bgasoft.com). Please do not use GitHub issues for support requests of that kind.

## Licence

Copyright (C) 2026 BGASoft Inc. and OpenBGA contributors.

OpenBGA Veterinary LIMS is free to use, with no licence fee and no per-user pricing. Its source is
published under the GNU Affero General Public License version 3 only (AGPL-3.0-only), so anyone
may use, study, change and share it under that licence. BGASoft offers optional paid
[hosting](https://bgasoft.com/openbga/) and
[support and implementation](https://bgasoft.com/services/open-source-support/).

If you deploy a modified version, set `SOURCE_CODE_URL` to the corresponding source so users
can reach it from the application's footer. The trademark notice and bundled component licences accompany the
software. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [Third-party notices](THIRD_PARTY_NOTICES.md).
