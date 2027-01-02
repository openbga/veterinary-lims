# OpenBGA Veterinary LIMS architecture

Each deployment serves one laboratory and its client organizations. A single Django application
renders the staff workspace and the client portal and stores their records in PostgreSQL. The
browser uses ordinary URLs and forms, with HTMX for partial updates. The application assumes
online access. Python dependencies are pinned in [uv.lock](../uv.lock) and browser assets are
served locally. [Browser dependency versions and licenses](../static/vendor/README.md)

This repository holds the frame, what every laboratory workflow needs before it has records of its
own, and the first of the domain: the laboratory's species and breeds, sections, specimen types and
units, animals with their identifiers, accessions received with their animals, and their specimens
decided on receipt, with tests ordered on them, labels and scanning. The rest of the domain (results, review, reports) is
planned work that registers its pieces with the frame ([roadmap](roadmap.md)); this page describes
what exists.

## Application boundaries

| Package | Responsibility |
| --- | --- |
| `config` | Runtime settings, URL configuration, logging and the digests the security settings compare |
| `accounts` | User identities, roles, explicit capabilities and their end dates, authentication and its limits, sessions, sign-in history, the second-factor rule's enforcement, compromised passwords, Confirm it is you, deactivation records, kept typing, single sign-on through the laboratory's OpenID Connect provider for linked staff accounts, the account administration console and the initial setup command |
| `core` | Laboratory profile (logo, certificates, privacy, security and laboratory director contacts), the dashboards by role and the registry of figures each app declares in its `dashboard.py` (`core.dashboards`, counted through the list's own `core.lists.ListQuery`), the security settings facts, session limits and the second-factor rule, audit events, access records, sign-offs, record retention statement, navigation, preferences, page help, lists and grids, announcements, What's new and the changelog, shared controls, request logging and limits, security headers, error pages and the demonstration commands |
| `clients` | Client organizations with parent organizations, sites, contacts, portal accounts and portal access, the staff timeline of an organization's changes, and the portal home page |
| `animals` | The laboratory's species and breeds, the animal's sex and age values (`animals/vocabulary.py`), the starter species `setup_lab` loads, what forms offer (`animals/selectors.py`), and animals with their identifiers and single-species groups at client premises |
| `catalog` | The laboratory's sections, specimen types and units, the test catalog (tests, components, choice lists and their values, and test revisions), the method register and its evidence, panels and their revisions (`catalog.panel_models`, `catalog.panels`), reference intervals (`catalog.intervals`), antimicrobial susceptibility breakpoints and organism groups (`catalog.breakpoint_models`, `catalog.breakpoints`: which row applies and how a value is interpreted), and what forms and later apps read (`catalog/selectors.py`, `catalog/revisions.py`) |
| `accessions` | Accessions: the record of one submission, its number (`accessions/numbering.py`, the one place the format lives), its subjects (individual animals, a group at collection and external pools), receiving, correcting and cancelling (`accessions/services.py`), and the reads later apps share (`accessions/selectors.py`); its specimens and the laboratory's rejection reasons (`accessions/specimen_models.py`, `accessions/specimens.py`, `accessions/specimen_selectors.py`); the tests ordered on them and the section worklists (`accessions/order_models.py`, `accessions/orders.py`, `accessions/order_selectors.py`) |
| `turnaround` | Laboratory working weekdays, holidays, numeric test targets and first completion times. Reads ordered tests for the dashboard, section deadlines and counts by receipt month. |
| `terminology` | Code maps: the laboratory's records linked by kind and local code to codes in external code systems, the CSV import of maps, the list of what is not yet mapped, and the one question a message asks (`terminology.selectors.code_for`) |
| `external_ids` | Identifiers that other systems give accessions, animals and specimens, the laboratory's list of those systems, the one matching rule (`external_ids/identifiers.py`), and the reads later apps share (`external_ids/selectors.py`) |
| `labels` | Specimen labels: the laboratory's label size, the record of each print, the label's content and layout (`labels/content.py`, `labels/layout.py`), the PDF (`labels/render.py`, ReportLab with the vendored DejaVu Sans Condensed font in `labels/fonts`), and the Scan page |
| `results` | Results of ordered tests: a line per component of the order's frozen test revision with its revisions and the order's comment (`results/models.py`), reading typed values and flagging numbers (`results/values.py`), the one call for the reference interval that applies (`results/intervals.py`), a susceptibility's interpretation and its frozen copy (`results/susceptibility.py`), entry and completion (`results/services.py`), and the reads later items share (`results/selectors.py`); its panels on the accession's and the order's pages come through `core/panels.py` |
| `conditions` | The laboratory's versioned list, matches made in the transaction that accepts a review and the private record of prior notifications, corrections and withdrawals |
| `indicators` | Monthly workload, receipt outcomes, turnaround and amended versions. Preserves each close and reasoned recount with its records. |
| `reports` | Released report versions of an accession (`reports/models.py`): the frozen copy of what each reports (`reports/content.py`), the release (`reports/services.py`), the PDF drawn from the copy alone (`reports/pdf.py`, ReportLab with the labels app's vendored font and pinned settings), the reads the dashboards and the portal share (`reports/selectors.py`), and the Reports panel on the accession's page through `core/panels.py` |
| `submissions` | Client declarations and original requisition PDFs, separate one-time receipts through the accession and specimen services, and scoped waiting lists. |
| `retention` | Local retention class versions and reviews, specimen location references and past disposal entries. The Technologist dashboard uses the specimen retention list’s dates and filters. |
| `custody` | Permanent legal-case designations, signed specimen transfers, corrections and the private custody PDF. |
| `billing` | Published prices, accession charges, payer and adjustment history, the final report supporting readiness, issued invoices and credit notes |
| `referrals` | Referral laboratory register, send-outs and immutable sources for original orders, their reviews and released copies |
| `imports` | Result file mappings per test kept as numbered versions, the bounded reading of delimited text and XLSX files (`imports/reading.py`), the preview and import onto a run through `results.services.save_results` (`imports/services.py`), the original files with their checksums, and each imported value linked to the result revision it wrote, shown on the order through `results.origins` |
| `attachments` | Upload inspection, file metadata and bytes, withdrawal, authorized downloads and the download answer every file download uses, for the record kinds that feature work registers |
| `assistants` | Assistant access through the Model Context Protocol ([assistant access](assistant-access.md)): the laboratory's policy and registered assistants (`assistants/policy.py`), client metadata documents (`assistants/clients.py`, fetched through `core/https.py`), the approval page and the OAuth authorization server (`assistants/consent.py`, `assistants/authorization.py`, `assistants/discovery.py`), the MCP server (`assistants/transport.py`), what an assistant may ask (`assistants/registry.py`) and the look-ups, each field declared with its class (`assistants/schema.py`, `assistants/lookups.py`), each person's connections and the administrators' activity list |
| `exports` | Administrator configuration of local report exports, the transactional outbox, retry history and protected handoff files |
| `jobs` | The notification outbox, the scheduled jobs command and its registry, and the account the jobs act as |

Views and forms handle HTTP input, display and validation. Domain services use the Django ORM,
database constraints and explicit transactions. An action that affects multiple records checks
its authorization and the current state, makes the changes and records their audit events in the
same transaction. Row locks and expected revisions protect decisions against concurrent changes.
A form posted with an earlier revision of its record is shown again, to anyone who may still read
the record, with what was typed and the reason it cannot be saved: nothing is written. After its
last lock a change reads the acting account and its scope again before it writes. A page whose
parts must agree is read and drawn in one snapshot of the database (`core.concurrency.one_reading`,
the signed-in account included); what drawing writes is saved after the snapshot
(`core.concurrency.after_reading`). The deployment's `TIME_ZONE` defines local input and display;
no request activates another zone. The laboratory profile records the zone selected at setup.

Feature apps extend the frame through registries rather than by editing it: attachment owners
(`attachments/owners.py`), scheduled jobs and notice topics (`jobs/registry.py`), navigation items
and sections (`core/templatetags/navigation.py`), capabilities (`accounts/roles.py`), starter data
`setup_lab` loads (`accounts.setup.SETUP_APPS`, each app's `setup.py`), the demonstration seed
(`core.seeding.SEED_APPS`) and page help (`docs/pages`).

## Authorization

Role and capability checks live in [accounts/roles.py](../accounts/roles.py). The six roles are
Django groups created by `setup_lab`: `admin`, `supervisor`, `technologist`, `pathologist`,
`client_services` and `billing`. The admin role includes the operational roles
(`effective_roles`). A capability is an explicit grant, to a person or a group, for a step that
needs a named person rather than a role; no role implies one, and the frame defines none
(`CAPABILITIES` is empty). Superuser and staff status only open the admin console. Portal accounts
have a client organization and cannot hold staff roles or capabilities. Client organizations are
changed by the supervisor and client services roles (`clients/permissions.py`); species and breeds
by the supervisor role (`animals/permissions.py`), and so are sections, specimen types and units
(`catalog/permissions.py`), as are tests, components and choice lists; animals and groups by the client
services, technologist and supervisor roles (`animals/permissions.py`); accessions are received,
corrected and cancelled by the client services and supervisor roles, and the number prefix is set
by the admin role (`accessions/permissions.py`); specimens are recorded and decided by the client
services, technologist and supervisor roles, corrected by the client services and supervisor
roles, and the rejection reasons kept by the supervisor role (`accessions/specimen_permissions.py`);
tests are ordered by the client services, technologist and supervisor roles and orders cancelled
by the client services and supervisor roles (`accessions/order_permissions.py`); every staff role
reads them all, the section worklists included.
Labels are printed by the roles that record specimens and the label size set by the supervisor
role (`labels/permissions.py`); every staff role reads them all and scans. Accessions in the portal use the reports app’s scope.

A capability given directly (`accounts.models.CapabilityEnd`) and a portal access
(`PortalAccess.ends_at`) may end ([accounts/grant_ends.py](../accounts/grant_ends.py)). The form
takes a last day; the end stored is the start of the next day in `TIME_ZONE` as set when the day
is saved, so a later zone change does not move it. Each form sends back, hidden, the day it
showed: a day sent back unchanged keeps the stored end (`grant_ends.chosen_end`), and any other
day is a new choice (today or later, within 100 years). There is one clock: every check compares
the end with `transaction_timestamp()`, the database's time at the start of the checking
transaction, in the statement that reads the grant, so every process agrees. The choke points are
`accounts.roles.direct_grants` (every check of whether an account holds a capability directly)
and `clients.portal.current_access` (every portal scope reading); the second-factor rule's SQL
repeats the same condition. An ended grant stays stored, giving nothing; removing a direct grant
deletes its end and a grant given anew starts without one. Known limits: a change that checked
the grant before the end and commits after it is a holder's change, since nothing waits for an
end, and paths that bypass `save()` (`QuerySet.update`, raw SQL) take no gate.

Use the same scoped query in lists, pages, lookups, counts and actions. Portal reads start
with the signed-in account’s organization and current access in `clients.portal`. A report
from another organization needs an authorized delivery to an additional recipient. A record
outside the account’s scope returns 404. Staff accounts receive 403. Without a current grant
for this organization, the account sees no accessions, shared reports or sites and sends no
new request. It can still read the requests it sent itself and see the contacts who serve the
whole organization.

A database trigger prevents switching between staff and portal accounts. Moving a portal
account to another organization resets its portal access in the same transaction
(`clients/signals.py`).
Checking a record's URL alone is insufficient for a file download: the registered owner's
`readable` selector must also pass (`attachments/owners.py`).

A form that changes roles, capabilities, security settings or another account's sign-in factors
mixes in `accounts.confirmation.ConfirmIdentity`: in the account administration the account, new
account, password, compromised-password, authenticator-removal and role forms, and the session
limits and second-factor rule forms. Unless the browser's session holds a re-authentication of
every factor the account has now, each within `ACCOUNT_REAUTHENTICATION_TIMEOUT` (the sign-in does
not count), the form adds the password and code fields and checks them before its own `clean()`,
so nothing is locked, decided or saved for a request that has not confirmed; the view's access
check comes first, so a refused request checks no password. Each factor proved is recorded as
allauth records a re-authentication, so allauth's own re-authentication pages and these forms read
the same records; a password re-authentication counts only while the account keeps the password
that was checked (a keyed digest of its hash in the session), a code only while it keeps the
authenticator the code came from and when it was given after its newest app was added. Failures go
through the adapter and allauth's signals into the sign-in history, as below. The confirmation
fields never count as a changed field. Ending sessions does not ask. The confirmation is read when
the save is checked and not held through the save. Tests run as confirmed unless marked
`confirmation` (the root and e2e `conftest.py`). `start_session` drops the re-authentication
records at every sign-in, even of the same account in the same browser.
[Confirm it is you](../accounts/confirmation.py)

## The acting account and the access gate

A change decides who may act from the acting account: active, a staff role or, for a portal
account, the access it holds. Reading the account again after the change's locks is not enough on
its own: PostgreSQL checks the rows a change names (its author, the audit event's actor, the
organization) at COMMIT, because Django declares foreign keys `DEFERRABLE INITIALLY DEFERRED`, and
that check can wait for another change. `accounts.acting.hold_actor` therefore holds the rows the
decision rests on `FOR KEY SHARE`, before the change's first other lock and until it commits: the
account, for staff its role memberships and groups and its capability grants, and for a portal
account its access and the sites it grants.

Each account also has an access gate, a transaction-level advisory lock. A change holds its
account's gate shared (`hold_actor`); whatever takes access away takes the gate of each account it
affects exclusively (`close_access`), in id order, before any row it locks: a save that
deactivates an account or moves a portal account to another organization
(`accounts.models.User.save`), the account page in the admin console, the role group page, a
portal access change, setting or moving the end of a capability given directly, and every removal
of a role, a capability or a portal site (the receivers in `accounts/acting.py`). It waits for that
person's changes under way. Advisory locks queue in order, so a change the person starts meanwhile
waits behind it, then reads the new state and is refused. Additions made on their own (a role
given in code, a capability added to a role) wait for nothing. A new password saved alone takes
the gate shared (`share_access`), after the session-ending lock below. `try_hold_access` takes the
gates without waiting, for scheduled work that must never wait. Because a person's own change
holds their account before any record, it and that person's deactivation wait for each other one
way, never in a cycle. [Acting account](../accounts/acting.py)

The account page in the admin console carries the account as it was drawn (a fingerprint of the
values it draws, `accounts.admin.PAGE_FIELDS`). After the gate it locks the account's row `FOR NO
KEY UPDATE`, refuses the save when what it reads then differs from what the page showed, writes
only the columns it edits, and saves roles and capability grants as the difference from that
reading, so the audit records only what this save added or removed.

Changes to client organizations, sites and contacts hold their actor and take the organization
directory lock (`clients.services.hold_directory`, a transaction-level advisory lock) when they
could change how organizations are found or checked: creating an organization, changing its name,
account code or parent (which locks the organization and then walks up the new parent's chain),
changing a site's code, and adding a contact or changing its name or email. They take turns, so a
parent that would now close a loop is refused and a code taken meanwhile is refused as a
duplicate. An organization's account owner is locked as `hold_owners` describes (the account `FOR
NO KEY UPDATE`, then its roles), after the directory lock and before any organization's row, so a
deactivation or role removal either committed before and refuses the owner, or waits for the save.
The demonstration seed holds the accounts it acts as (`accounts.acting.scope`).
[Client services](../clients/services.py)

## Access records

A sensitive read leaves a `core.models.AccessRecord` ([core/access.py](../core/access.py)): the
account that made the request, as signed in when its view was called (`AccessBindMiddleware` keeps
it in `process_view`, so a page that signs the browser out while it is drawn is still recorded for
it; by id, no database constraint, as for the sign-in history), the capacity (laboratory or client;
an account's kind never changes), the kind of read (`record`, `history`, `access` or `file`), the
record read (`object_type` as a model label and `object_id`, generic so that any app's records fit),
and the request ID that `core.request_logging` generates, never what was shown. Feature views call
`access.note` once access is decided and what they show is read; `attachments.views.download` does
for every file download, after the bytes are read. A refusal raised before the note records
nothing. `AccessBindMiddleware`, the innermost middleware, moves what the view noted onto the answer
it returned and drops it when the view raised (`process_exception`); `AccessRecordMiddleware`,
inside the request log middleware and outside the session middleware, writes in one statement what
the answer it is about to send carries, so a page drawn in `one_reading` writes after its reading
has ended, and an answer another layer put in the view's place carries nothing. A HEAD request and
an answer of 500 or more record nothing; when the write fails, the middleware raises and the answer
becomes a server error, so nothing read is sent without its record. `access.keep` hands the same
middleware a row of another append-only table, written on the same terms. The table is kept apart
from `AuditEvent`, so a record's history lists its changes only; a trigger
(`prevent_record_mutation`, core migration 0002) refuses `UPDATE` and `DELETE`, and the model has
no permissions and no admin. Change events carry the same request ID (`AuditEvent.request_ref`).
Not covered: code that signs another account in during a request (nothing here does) does not
change the account recorded, and a deployment's own template-response hook that replaces a
deferred page leaves the records with the answer Django ends with.

## Assistant access

`assistants.middleware.ProtocolBoundaryMiddleware`, before the session middleware, answers 404 for
the MCP and OAuth addresses while the policy is off or `PUBLIC_URL` is not an HTTPS origin, and
removes cookies from the machine addresses so that no browser session reaches them. Every token
and every call is decided in one transaction that holds, in order, the account
(`accounts.acting.hold_actor`), the policy's advisory lock (`assistants.base.hold_policy`, shared;
administrators' changes take it exclusively) and the connection's row, so a role removal, a
deactivation or a policy change either commits first and is seen, or waits. The call's activity
record is written in that transaction. Connections, codes and tokens keep only digests; database
triggers (assistants migration 0002) refuse changes to an approval's terms, reviving an ended
connection, reusing a code or token, and any change or deletion of an activity record.
A look-up runs in that transaction under a savepoint, calls the same selectors and role checks as
the page that shows the record, and passes its answer through its declaration
(`assistants.schema.Tool.project`), which drops the classes not allowed now and refuses an
undeclared field or a value of another type.

## Security settings

`core.security_settings` reads what protects sign-in and sessions from the running configuration
and the database on each request and stores nothing. It groups its facts as Sign-in, Sessions,
Records and history, and Connection. Each fact describes this release's configuration and follows
the deployment settings read from the environment. The code-level settings a fact depends on are
listed with their release values (`RELEASE`), and the settings module and the digests of
`config/settings.py` and `config/logging.py` are pinned. The settings record both digests while the
configuration loads, through each module's own loader (`config.digest`), so the comparison is of
the configuration's source files as read while it loads. It does not identify the bytecode Python
ran: Python's cache can run older bytecode in rare cases (bytecode compiled in unchecked-hash mode,
or a source replaced within the same second at the same size). The image writes no bytecode for its
own source. When a deployment loads another settings module, the page names that module instead of
the files. When a deployment changes one, the fact says so and names it instead of describing it.
Whoever changes either file checks the facts and updates the pinned digest (a test fails until
then). The page and the laboratory profile read in one snapshot and are drawn after it. A laboratory
setting on that page is a row with a revision, written the first time it is saved: its change holds
the acting account (`accounts.acting`), takes its lock, checks the revision the form showed and the
role as the account is held, requires a reason and records one audit event, as the session limits
do in `core.session_limits`. The same change updates [the safeguards reference](safeguards.md).
[Security settings](../core/security_settings.py)

## Required second factor

`core.second_factor` holds the laboratory's rule (`SecondFactorRule`, one row, saved like the
session limits) and turns it into one condition on the accounts table, used both to decide for one
account and to count them, so the page and the sign-in agree. The rule covers every staff account,
staff with chosen roles (matched as `effective_roles` counts them), accounts that can open the
admin console, and portal accounts. At sign-in, `accounts.sessions.start_session` records on the
new `AccountSession` row whether the rule covered the account then (`second_factor_required`).
`accounts.enrolment.EnrolmentMiddleware`, after `SessionLimitMiddleware`, reads in one statement on
each request that flag, whether the account has an authenticator of a type the deployment offers
(`MFA_SUPPORTED_TYPES`) other than recovery codes, and whether the rule as it stands still covers
the active account; while the flag is set, there is none and the rule covers it, only the setup
routes (`ALLOWED_VIEWS`) are reached. Other requests are sent to the setup page: redirected (the
first GET opened in the window is remembered for Continue), told to load it in the whole window
(HTMX and the form dialog) or refused with JSON for scripts. Deciding at sign-in keeps open
sessions and their unsaved forms going when the rule changes; deciding each request from the factor
keeps a session that removes its only authenticator held. The rule, the account and its groups
are read in one statement. Continue's page is kept in the browser's session, which Django writes as
a whole, so two tabs choosing Continue at the same moment can both go there. Limitations of
allauth's own sign-in steps are documented with strict xfails in the tests: a stored credential of
a type the deployment does not offer, when it is the account's only authenticator, leaves password
sign-in asking for a code the account cannot give, and an account without a password whose
recovery codes are all used is asked for a code to confirm before adding an app; a superuser
removes the stored credential in the admin console (Authenticators). allauth's refusal to add an
authenticator while an address record is unverified is off (`MFA_ALLOW_UNVERIFIED_EMAIL`): sign-up
is closed, and on a deployment without outgoing email a required account holding an unverified
address could otherwise never enrol. [Required second factor](../accounts/enrolment.py)

## Sessions

Each sign-in is an `AccountSession` row, created by Django's `user_logged_in` signal once every
sign-in step has passed and carried in the browser's session by its id
([accounts/sessions.py](../accounts/sessions.py)). `SessionLimitMiddleware` runs after the session,
authentication, message and locked-credentials middleware. Before anything acts for the account it
reads the row and the limits for the account's audience (staff or client portal) in one statement,
by the database's clock. A missing, foreign or ended row signs the browser out. A row past a limit
is locked and read again: if it had still passed a limit as of the request, by its values and the
limits as they stand, it ends with the limit passed first and the moment it passed, the browser is
signed out and a notice is kept for the sign-in page; if it had been extended or a limit
lengthened meanwhile, the request goes on. A request that goes on counts as activity once it
reaches its view, after its CSRF check and the locked-credentials check: one statement moves the
last activity to the database's clock at that moment (never back) and matches only an open row
inside both limits. A row another transaction holds at that moment is skipped, not waited for,
except by Stay signed in. The status address the page asks before warning is not activity. A page
opened with GET then goes on as a signed-out visitor and its sign-in returns to it; a form, a
dialog or a script request is answered at once. `NoStoreMiddleware`, the outermost layer, marks
every answer to a signed-in session, and to a request with a session cookie answered before that
was known, `no-store`, except static files and a response that opts out (`vr_cacheable`, the
laboratory's logo). The limits are rows of `core.SessionLimit`, one per audience, absent until
first saved.

A change that holds its acting account (`hold_actor`) also holds the request's session row `FOR
SHARE` and is refused (`SessionEnded`, answered like a session found ended) once the row has ended
or passed a limit, so ending a session waits for such a change under way. Deactivating an account
ends all its rows in the same transaction (`accounts.models.User.save`); any change of the stored
password ends all of them except, when the account changes its own password other than by an
emailed reset and the request keeps Django's session valid, the row of the request making the
change. Rows a browser abandoned stay open until they pass a limit; they are closed as expired,
and logged, when the account next signs in or its sessions are ended. The rows are kept after they
end. A row records the browser's `User-Agent` (printable, cut to 300 characters) and the client
address at sign-in, by the trusted proxy settings the sign-in limits use. Where you are signed in
(`accounts.session_list`) lists the account's rows that are open and inside both limits, and the
person ends one other row or every other row; a superuser ends every row of an account from the
account administration, with a reason. Each of these endings takes, before anything else, a
session-ending advisory lock for each account whose rows it ends and for the acting account, in key
order, then holds the acting account. Every ending of rows locks all its rows in one statement, in
id order, waiting for a change under way that holds one, then decides each in a new statement of
the same transaction: a row that has passed a limit by the database's clock then ends as expired,
at the moment its limit passed; any other ends as asked. One `account.sessions_ended` audit event
names the rows ended as asked, never their browser or address.

Passwords are checked by the validators in `AUTH_PASSWORD_VALIDATORS` (`accounts.passwords`):
15 characters, or 8 where the laboratory requires a second sign-in factor of the account, no
common or expected password, no composition rule, and no password marked as compromised for the
account. Every form that sets one runs them, and so do `setup_lab`, `changepassword` (replaced by
`accounts.password_command`, which saves the password alone) and the demonstration seed. The
checks read what they compare when the password is checked, just before the save: the length reads
the second-factor rule and the account in one statement (`core.second_factor.requires`). A reset
link's token also covers whether the account is a shared demonstration account
(`accounts.tokens`). allauth's sign-in limits and its other counters live in the database cache
`core.cache.SharedCache` (`CACHES`, the table `veterinary_lims_cache` created by a `core`
migration, outside the models so that `reset_demo` neither reads nor erases it); allauth
serialises each count with a lock entry added to the same table, and the table's primary key makes
that addition atomic across processes. Keys are HMACs, every write removes expired entries and
never a live one, and an entry lasts at least as long as asked. Two allauth behaviours remain,
documented with strict xfails: a completed second factor, and a password reset, clear the failures
counted for their address; and giving back an attempt removes every attempt recorded at the same
clock reading.

Marking a password as compromised (`accounts.compromised`) takes the session-ending locks of the
superuser and the account, holds the superuser, then locks the account's row `FOR NO KEY UPDATE`,
so a password saved with the whole account (setup, a command) has committed or waits. It decides
from that reading, including a keyed fingerprint of the stored password that the page was drawn
with (`drawn_password`, an HMAC under the deployment's secret key), records a `CompromisedPassword`
row with a copy of the stored hash, ends the account's rows and records one
`account.password_marked_compromised` event without the hash. A sign-in takes the same
session-ending lock in `start_session`, so it either started before the mark and is ended by it, or
reads the mark: a sign-in whose steps include no second factor or emailed code inserts its row
already ended. An open row of a marked account has therefore proved more than the password, and
`PasswordChangeMiddleware` (after `EnrolmentMiddleware`) holds it to Choose a new password.
`User.save` lifts the open mark in the same transaction when a password is chosen.
`MarkedPasswordValidator` compares a new password with each mark's hash. All of this runs in the
application: a process of an earlier release, still serving during a deployment or after a
rollback, neither enforces nor lifts a mark ([operations](operations.md)).

Each account's sign-in history is a `SignInEvent` row per entry
([accounts/signin_history.py](../accounts/signin_history.py)): the kind (signed in, sign-in refused,
sign-in failed, too many failed attempts, re-authentication failed, signed out), the factor a
sign-in proved or the step an attempt failed at (`SignInFactor`), the session ending, the session's
id (not a foreign key: the session row is state, this is history), and the browser and address as
`accounts.sessions.reported_by` gives them. Triggers (`accounts` migration 0003) write a row for
each `AccountSession` inserted (signed in, or sign-in refused for a row inserted already ended,
which is how a marked password alone is refused) and for each row whose `ended_at` is first set
(signed out), in the statement that starts or ends the session, so every path that starts or ends a
session leaves its entry in the same transaction. A third trigger refuses `UPDATE` and `DELETE`;
`reset_demo` empties the table with `TRUNCATE`, which row triggers do not see, and the account
reference has no database constraint (`db_constraint=False`, `DO_NOTHING`): an entry outlives its
account. The application writes the other kinds through `accounts.signin_history.record`:
`accounts.adapter` a password not accepted at sign-in or on re-authentication, one refused by the
failed sign-in limit and the right password or emailed code of a deactivated account;
`accounts.signin_log` an emailed code that was entered, or a second factor, not accepted, from
allauth's signals; `accounts.forms.RecordedLockout` a second factor refused by the limit before it
was checked; and the two Change password forms a current password not accepted. A refusal by the
limit is written only when none for the same account, step and address was written in the last
minute, under an advisory lock for the account. A wrong password at sign-in is recorded only for
the one account its username or email address names in any letter case
(`accounts.signin_log.accounts_named`), and not at all when it names none or several. No history
entry holds a submitted identifier, password or code. The table has no model permissions and no
admin; the page (`accounts.session_views.sign_in_history_page`) reads the account's own rows of the
last 90 days, at most 100, newest first, and hides the browser and address of every row but the
current session's for a shared demonstration account.

What a person was typing is kept across a sign-out by a limit
([accounts/kept.py](../accounts/kept.py)). A full-page form drawn with `{% form_page keep=... %}`
carries a hidden token signed for its account, its session row, the form's key and the names of the
visible fields a person types in or chooses from. Files, passwords and fields listed in
`never_kept_fields` are excluded. A form with more than 200 eligible fields gets no token. The new client organization form keeps typing
(key `client-new`, passed as `keep` to `core/record_form.html`); feature forms opt in the same way.
Once the page learns that its session has ended it sends what is typed with the token to
`account/session/keep/`, which needs no session and no CSRF token (the signed token is the proof)
and is not activity. A form posted after its session ended is kept from its post. A copy is
inserted, in one statement by the clock when it runs, only when the token's row ended by a limit
less than 24 hours earlier, the account is active, no Sign out came after, and a typed field holds
text. Each copy is bound to the browser by the digest of a value in a cookie of its own
(`veterinary_lims_kept`), so a shared account never hands one person's typing to another. The same
form drawn for the same account in that browser on a page opened with GET is drawn with the newest
eligible copy as its initial values, before its fields render, so nothing depends on scripts; a
choice no longer offered or a field no longer on the form is left as drawn, and the page says so.
The copies are locked `FOR UPDATE SKIP LOCKED` and emptied in a savepoint of the page's reading, so
a page that fails rolls the take back and a page that finds the copy held by another gives nothing
back. A form that posts the revision it was drawn from names that field in `kept_revision`; the
copy keeps it and the save is checked against the record as it stood when the person typed.
A form can also name its signed offer in `kept_claim`. The recovery token binds the field name
and the digest of the offer to that drawing. The copy can hold the matching offer within the
usual size limits. On recovery the form checks the saved choices against its current offer.
Sign out discards the copies, and the scheduled job `remove_kept_typing` removes them 24 hours after
their session ended. Copies have no audit event and are never logged. Not covered: in a browser
that has no cookie yet, answers of two different sign-ins arriving in either order leave one
sign-in's value; and if the cookie is deleted while two pages of an ended session send their
typing, only one copy comes back.

## Interface language

Each person's language is a presentation preference (`core.preferences`, key `language`), written
only by the Language page ([core/language_views.py](../core/language_views.py)); English stores
nothing. A shared demonstration account (`credentials_locked`) keeps it in the browser's session
instead, since every visitor signs in to the same account. `LanguageMiddleware` ([core/language.py](../core/language.py)) runs after authentication,
activates that language for the view and the layers inside it, names it in `Content-Language`, and
puts English back once the answer is ready, so an outer layer or the thread's next request never
inherits it. Visitors who are not signed in get English; the browser's `Accept-Language` is not
read. `settings.LANGUAGES` lists the ten languages and `locale/` holds one catalogue each, with
the compiled `.mo` committed beside its `.po` (the image has no gettext; `tests/test_language.py`
checks that they match and that every message is translated). Python marks text with
`gettext_lazy`, or `gettext_noop` where it is translated when drawn (the navigation), and templates
with `{% translate %}` and `{% blocktranslate %}`. Text a catalogue leaves out falls back to Django's
and django-allauth's own catalogues, then to English. Arabic and Urdu set `dir="rtl"` on the page,
which loads Bootstrap's right-to-left build; `static/css/app.css` uses logical properties
(`inline-start`, `inline-end`) only, so it mirrors with it, and icons that point along the line are
flipped there. Numbers and dates keep English's formats in every language (`config/formats`,
`FORMAT_MODULE_PATH`): a decimal keeps its point, so a value typed, shown or read back by a script
reads the same; only month and weekday names follow the language. Records, identifiers, reports and
the audit trail are never translated. A page whose own text is translated (the staff Dashboard, Accessions list, Specimens list with a specimen's page, the forms of received, derived and pooled specimens and Receipt decisions, Worklists and section worklists, Turnaround and Monthly turnaround, Pathology cases, Review results, Result entry with each section's list, Returned results, Critical results without a call, Client organizations with an organization's page, timeline and form and the forms of its sites, contacts, portal access, groups, animals and animals' identifiers, a group's page, an animal's page, an external identifier's page and forms, Find by identifier and the External systems list with a system's page and form, the Species list with a species' page and the forms of species and breeds, Submission requests with a request's page, Report deliveries, Send-outs with an order's referral and its forms, Referral laboratories with a laboratory's page and form, Holds with a hold's page and forms, Affected reports with a version's recipients, Runs with a run's page and forms, Control materials with their forms; the client portal's home,
Requests with a request's page and New request, Reports, a submission's page, Invoices and
Preferences; for every account, Where you are signed in, Sign-in history, Single sign-on, Choose a new password and Set up a second sign-in factor; Connect an assistant, Assistant connections, All assistant connections and End connection) puts `{% frame_lang %}` in the layout's `main_lang` block, which the form dialog's
fragment shares; elsewhere `<main>` says it is English
(`core/templatetags/interface_language.py`). The form dialog around that fragment is the frame's: its
controls, messages and question about unsaved changes follow the language on every page, and
`static/js/form-dialog.js` marks the page's title and header actions it shows with the page's language. The warning before an
automatic sign-out (`includes/session_warning.html`) and the notice on typing given back
(`includes/kept_notice.html`) are the frame's too: the warning carries the message its script shows in
`data-vr-label-failed`, and each part of the notice names its language, since the form around it may be in
English. What the scripts say about a request (one that failed, a display setting or a History order that was not
saved, a form being sent) is on `<template id="vr-request-error">` in `layouts/document.html`, a
`data-vr-label-*` attribute each: `static/js/app.js` shows the one a `vr:request-error` event names, marked
with the person's language. What `static/js/controls.js` adds to date fields, pickers and search boxes is on
`<template id="vr-control-words">` (`includes/control_words.html`), on every page; `static/js/app.js` takes the words
of the filter over a long checkbox list from there on a translated form. In a `<main>` that is still English the
script marks each part with the person's language, but keeps a phrase that quotes the field's label ("Any status") in
English, like the label. The tools of a History panel (its filters, Order and Show all, `includes/history_panel.html`) are
the frame's as well; an entry is the page's, and a translated page passes `translated=True` to `{% history_item %}` for its
"by", Reason, What changed, Field, Was, Now and "Changes the interval basis". The calendar takes its month and weekday names from the browser for that language, with
Gregorian years and the digits a date field reads; weeks start on Sunday in every language. A file picker
carries its own words on its box, so only a form with one has them: `widgets/file.html` for `controls.js`, and
`widgets/attachment_files.html` for `attachments.js`, where the limit of files takes the language's plural. The box
names the person's language. The page's refusal of a file after it was sent is the form's own message and stays in
the page's language (`attachments/limits.py`: `human_size` in a message, `size_in_words` in the picker). The error pages (`layouts/error.html`) are translated pages; the server error page takes the language active
when the view failed, which needs no request or database. A visitor who is not signed in gets them in
English, and so does anyone when a request is refused before `LanguageMiddleware` runs, or a layer outside it
fails afterwards (an access record that cannot be written, for example). A form that could not be verified is
refused inside it, so that page is translated. The Dashboard's figures are worded where each app declares them
(`<app>/dashboard.py`, `gettext_lazy`), what they count from `COUNTED_NOUNS` in `core/templatetags/ui.py`,
which keeps each noun's plurals, and a sentence built from parts (Deviations without client consultation)
is built in English and translated whole. How long the oldest record has waited uses Django's words, marked
again in `core.dashboards.DURATIONS` since Django has none in Hindi, Bengali or Urdu. The role that names
each dashboard stays in English, as in the account menu, and says so. `tests/test_dashboard_languages.py`
fails for a figure whose words are not marked. A filter another app adds to the Accessions or
Specimens list (`reports.selectors`, `billing.dashboard_filters`) marks its own words too, which
`accessions/tests/test_accession_list_languages.py` and
`accessions/tests/specimens/test_specimen_list_languages.py` check. A choice label the model keeps in English for staff
pages gets a translated name where a translated page shows it (`clients.portal.SITE_KINDS`,
`accessions.wording`, `billing.portal_views.KIND_NAMES`, `submissions.selectors.STATUS_NAMES`,
`submissions.forms.SCHEME_NAMES`, and a sign-in entry's event and details in
`accounts.signin_history.KIND_NAMES`, `FACTOR_NAMES` and `ENDING_NAMES`). A confirmation dialog on a
translated page passes `translated=True` to `{% confirm_dialog %}`, which then says it is in the
person's language and translates its Cancel and Close; otherwise it says it is English. Email notices are worded away from any request: the outbox
(`jobs.outbox`) calls each topic's handler under English, and the handler words its notice under
`core.language.of_account(account)`, the receiving account's language read at that attempt, and
passes it on as the email's `Content-Language` (`reports.notices.prepare`,
`accounts.security_notices.prepare_security_notice`). So the language of the person whose request
made the change, active when a first attempt runs after its commit, never reaches the notice. A
contact without an account, and a shared demonstration account, get English. The emails
django-allauth sends follow the same rule: `accounts.adapter.ClosedSignupAdapter.send_mail` words
each under `of_account` of the account it goes to (the context's `user`, or for a sign-in code the
active account with that address, as allauth's request form finds it) and names that language in
`Content-Language`, so a code or a reset link asked for from the English sign-in pages arrives in
the account's language, and the reply to an unknown address in English. The templates of the code,
reset and confirmation emails are copied into `templates/account/email/` with allauth's English
wording, so their text is in the application's catalogues, including the languages allauth's own
catalogues lack. allauth's pages for a signed-in person (Change password, Set password, the password reset pages, Email
addresses, Confirm email address, Two-factor authentication with its pages, Confirm access and Sign
out) keep its templates, with the few this application words or extends in `templates/account/` and `templates/mfa/`; `accounts/allauth_messages.py` marks the text they show, so it is in the
application's catalogues too, in every language and in the menu's own terms. A reset by emailed link
ends every session of the account, so the page after it is in English and `add_message` words its
notice in English, like the sign-out notice on the sign-in page. An allauth upgrade
that rewords a marked message, or adds English to a page the tests read, fails
`accounts/tests/test_account_page_languages.py`. Where a view serves a staff page and a portal page, the portal page has its own templates (`submissions/portal/`), some of whose parts the translated staff pages share, and Receive request stays English: `RequestForm` builds
a receipt's form under English. A receipt stores its differences in English; a request's staff page words them again
from the two copies kept with it, and shows them as stored if they no longer compare the same (`submissions.comparison`).
A message a service raises for both is marked with
`gettext_noop` and translated only where the portal shows it (`submissions.views.portal_errors`);
`accounts.session_list` raises its refusals the same way, and `accounts.session_views` words them.
The password rule (`accounts.passwords`) is worded in the active language wherever it is stated or
refuses a password. Django's own lines of it are marked there too, since Django has no Hindi, Bengali
or Urdu for most of them, and a line about another account's password (the admin console) is reworded
in English before it is translated whole. The reasons Set up a second sign-in factor gives
(`core.second_factor.reasons`) keep each role's English name, as the account menu shows it, marked
English. The fields that confirm it is the person (`accounts.confirmation`) are drawn on translated
and untranslated pages alike, so a form whose page is translated says so (`confirm_translated`) and
the others keep them in English; django-allauth's own refusals there follow the language everywhere.
Single sign-on's messages (`accounts.single_sign_on`) are marked with `gettext_noop` and worded by
the page and by the answer to a person who is signed in; a refused sign-in is told on the sign-in
page, in English, and the admin console stays in English. The provider's name is the deployment's
own; only the words used without one are translated. The pages where an assistant is approved, listed
and ended are translated, while a look-up's title and a class of fields keep English in their
declarations (`assistants.lookups`, `assistants.models.Disclosure`), marked with `gettext_noop`:
the assistant is told the titles, the settings show both, and an approval is bound to the titles and
the classes' keys (`assistants.consent._snapshot`), so a language changed while the page is open
leaves the approval as it was. Only the approval page words them. The shared list parts (toolbar,
chips, states, footer, pager and the Columns dialog) are the frame's, so they follow the language on
every list, and so is a record page's foot ("Viewed … by …", `includes/record_foot.html`); a list's noun is translated where `LIST_NOUNS` in `core/templatetags/ui.py` has it and is
otherwise the page's own word, marked English.

## Sign-offs

A sign-off (`core.models.SignOff`, written only by `core.signoffs.sign`) is one person's signature
on one record, named by `record_type` (an app label and model name) and `record_id` without a
foreign key, so one table serves every feature that asks for a signature. The feature decides who
may sign, checks the password entered again, holds the acting account and locks its record, then
calls `sign()` in the transaction of the change the signature makes and its audit event; `sign()`
refuses to run outside one. `content` is exactly what was signed: the facts the feature passes, the
record named, the meaning (`approved`, `reviewed` or `acknowledged`), and the signer's id, name,
username and roles as they stood (`roles_label`), with the time by the application's clock, as JSON
with sorted keys and no spaces. `checksum` is its SHA-256. The signer is kept by id without a
foreign key constraint, as for access records. Pages show who signed, with which roles and when,
from the sign-off's own columns, and `intact()` compares those columns with the content and the
content with the checksum. The trigger `sign_off_immutable` refuses `UPDATE` and `DELETE`, and
`reset_demo`'s `TRUNCATE` is not seen by row triggers. Narrative result approval uses this record.
The laboratory director is a third `LabContact` kind; `core.lab_profile.contacts()`, which Security
settings and the profile's contacts panel list, leaves it out, and `director()` reads it, so that
signed records can show the name beside a signature. Naming a director gives no one any right.

### Custody signatures

The accession panel shows the designation to specimen recorders. Receivers mark a case and
correct transfers. Each transfer and correction requires a fresh password check through the
sign-in adapter. A browser confirmation cannot substitute for it. The write holds the acting
account, verifies that the checked password still applies, then locks the accession and specimen.
Each entry signs the stable identifiers, transfer facts, correction link and reason, and the
preceding signature's checksum. The event, its signature and its audit event commit together.
A handover correction writes two such corrections in one transaction: the first renames a
recipient the following transfer still names as its giver, and the entry signed next must correct
that following transfer. The database checks that agreement when the transaction commits
(`custody_handover`, a deferred constraint trigger), so a lone correction that breaks the chain is
refused.

[Custody history](../custody/chain.py) verifies each signature against its entry and the ordering
of transfers before drawing the page, preparing a new entry or generating the PDF. The PDF is
a current reading of the record. Released reports remain separate. The history keeps the parties
and seal, while the audit and access records identify the entries or case without those details.
The database refuses updates and deletions. Reversing the migration is refused while records or
their history exist.

## Scheduled jobs and the outbox

`manage.py run_scheduled_jobs` runs every job in [the registry](../jobs/registry.py) once, in
order, holding a PostgreSQL advisory lock so two runs never overlap. The registry holds
`send_notices` (`jobs.outbox.deliver_due`), `remove_kept_typing` (`accounts.kept.remove_expired`),
`close_indicators` (`indicators.services.close_months`) and `dispatch_exports`
(`exports.outbox.deliver_due`). Jobs that record notices come before the one that sends them. The
same registry holds the notice topics. Each job works in short transactions and locks each record
it changes the way the services do. A busy record waits for the next run. A job that fails is
logged with its error's class and frames, and
the remaining jobs still run. The command exits with an error when any job failed. Each job's last
run is kept in `JobState` for the Scheduled jobs page, which administrators read and which has no
settings.

A job that changes a record acts as a dedicated "Scheduled jobs" account
([jobs/actor.py](../jobs/actor.py)), created on first use, inactive, with no usable password, role or
deliverable address (the reserved `.invalid` domain). Its id is stored in `JobSettings`, not looked
up by name. Its name and address are a base name with a random suffix drawn when it is created, so a
person's account saved at that moment meets neither unless it is given that very suffix, which
nobody can know before it is drawn. A job decides from records read under its own locks, and takes
the access gates of the people it names without waiting (`accounts.acting.try_hold_access`), leaving
the record for the next run when one is held.

The notification hooks record one notice per recipient in the outbox inside the change's
transaction, holding ids, event codes and a record's number only. After commit each notice gets its
first attempt. At every attempt the topic's handler (`NOTICE_TOPICS`) takes shared locks on the rows
its decision rests on, decides from that reading whether the notice still applies, and builds the
email from the fields the topic allows, with a link to the deployment. The notices one transaction
records get their first attempt together after it commits, sharing one wait for the mail server and
stopping at its first refusal; a savepoint that rolls back takes its notices with it. The locks hold
until the notice is sent, so a change to those rows waits; rows are taken without waiting where
possible ([jobs/locks.py](../jobs/locks.py)), so an attempt never waits while holding a lock a
writer needs. A failed attempt is counted and retried later; delivery is at least once. [The
outbox](../jobs/outbox.py)

For `accounts.security`, the compromised mark, the admin console's
authenticator removal and the person's own two-factor pages record one notice per change, with
event codes, the actor kind, factor types and the time. allauth's Activate, Generate and Deactivate
views are served by `accounts.mfa_views` at allauth's paths and names (`accounts/mfa_urls.py`,
included before allauth's URLs), running allauth's flow in one transaction that locks the account's
row first and records the audit event and the notice with it. At each attempt the handler holds the
account's row shared and sends only while it exists, is active and has an email address, worded
from a fixed allow-list with the security contact read then. [Security
notices](../accounts/security_notices.py) and [two-factor views](../accounts/mfa_views.py)

For `reports.release`, [report notices](../reports/notices.py) group eligible portal accounts
and the submitter’s active Results and reports contacts by address, ignoring case and
surrounding spaces. A contact needs no sign-in account and must serve the whole organization
or the active submitting site. A notice refers to the version and carries only the accession
number and event code. Each original route keeps a protected account or contact ID and a keyed
digest of the address scoped to the version. Additional portal routes also identify the
original delivery.

Before sending, the handler takes shared locks without waiting on the accession, site and
original recipients, their grants, preferences and site links. An account access change also
closes the account’s gate. An attempt deferred by a busy row or gate costs no retry. At least
one original route must still qualify with the same address. The message takes the laboratory
and accession number from the frozen copy and links to the accession’s authorized page in the
portal. The client reference appears only when every original route was a submitter route.
A shared address keeps the shorter message even if the additional recipient no longer
qualifies. Seeding, a demonstration marker or any demonstration specimen on the accession
suppresses report mail. The check runs when recording a notice and again before sending.

`ReportNoticePreference` belongs to the portal account. No row means enabled at revision zero.
The service locks the acting account even for a first change, checks the form's original state,
and records the change with its audit event. Presentation settings and security notices do not
read this choice.

## Reference data

Records and tests point at the laboratory's own lists through a short local code that never changes
once saved, so a later code map can point an external terminology (SNOMED CT, LOINC, UCUM, a
national network's value set) at it without touching the list. External codes are never stored on
these rows, with one exception the roadmap asks for: a unit's optional UCUM code, which the
laboratory types and the product never fills. A species' code, and a breed's code once given, never change, and a breed never moves
to another species: `animals.services` refuses it with a message and a database trigger refuses it
on any path (`animals/migrations/0002_database_rules.py`). Codes are stored in capitals. A species
or breed is retired instead of deleted, and the database refuses a deletion, so an id and the
history recorded under it keep naming one record; `animals.selectors` offers only active ones, plus the one a
record already names. Common names are unique among active species and breed names within their
species, both ignoring capitals, by database constraints whose messages the services return
(`core.constraints.save_unique`).

A breed's change holds its species `FOR SHARE` before the breed's own lock, so retiring a species
waits for a breed being added or reactivated, and the breed change that follows reads it retired:
a retired species takes no new breed and reactivates none. The product ships species names
(`animals/starter.py`, loaded by `setup_lab`, which never changes a species that exists and never
adds a starter whose common name the laboratory keeps, active or retired) and no breeds; the
demonstration seed adds a few breeds.

Sections, specimen types and units (`catalog`) follow the same rules with the species' code format:
a code never changes once saved, nor does a record's id (its audit events name it by id), and no
record is deleted (`catalog/migrations/0002_database_rules.py`). Unapplying either catalog
migration is refused, before any trigger or table is removed, while any of these records, or any
audit event of one, exists, since the history would stay and attach to new records with the same
ids; an empty database reverses cleanly.
`catalog.selectors` offers active ones plus the one a record names. Section and specimen-type
names are unique among active records, ignoring capitals. A unit's symbol is what a report prints:
it is stored as typed apart from the spaces around it, unique as stored (so `mg` and `Mg` are two
units), and refuses control, formatting and line-separator characters anywhere in it (Unicode
categories Cc, Cf, Zl and Zp, such as a tab, a zero-width space, a soft hyphen or a line
separator; other characters are kept as typed), and may be corrected with a reason, since a report keeps what it printed. A UCUM code is
checked only for its characters (7-bit ASCII 33 to 126, no spaces, UCUM §3), not against the UCUM
tables, which the product does not ship. A section's lead must hold the supervisor role (an
administrator does) when chosen: the change holds the account and its roles before the section's
row (`clients.services.hold_owners`), so a deactivation or a role removal waits for it; a lead
who later loses the role stays until the section's lead is changed. `setup_lab` loads none of these:
each laboratory's sections differ, and units without UCUM codes would be half a list ([open
decision](roadmap.md#open-decisions) 8); the demonstration seed adds examples.

The test catalog (`catalog.lab_tests`, `catalog.choice_lists`) keeps a `Test` and its `Component`s
as the stable records: an interval, an order or a result points at them by id. Every saved change
to a test or one of its components ends, under the test's row lock, with `catalog.revisions.freeze`:
when what the test is (its code, name, section, species, specimen types, turnaround, note, and its
active components in print order with their kind, unit, decimal places, choice list and
any titre settings or numeric calculation) differs
from its current revision, read after that lock, a `TestRevision` with the next number is written
as JSON (schema `vl.test-revision/1`) and becomes `Test.current_revision`. Retiring or reactivating
a test alone never writes one: its status is not part of a revision. Keeping an earlier revision
therefore never depends on asking whether the test is in use: a later app stores the revision
current when it orders and reads a result's line from it (`catalog.selectors.revision_components`).

Each record a revision names is given by id and code with its name or symbol as it read when the
revision was written, read under a `FOR SHARE` lock, so the labels come from one committed state.
A correction of a unit's symbol or a section's name elsewhere does not change a revision already
written: it shows from the test's next revision. A result therefore copies the unit symbol it
prints from the unit as read under lock when the value is saved, not from a revision's frozen
label, so that a corrected unit applies to every result entered after the correction.

Every service of the `catalog` app takes its row locks in one order and never goes back up it
(`catalog/lab_tests.py`): (1) the acting account; (2) the test, `FOR UPDATE`, when the change
belongs to a test, followed by (2a) methods and (2b) evidence in ascending id order when needed,
then (3) that test's components and (4) reference intervals in ascending id order and
(5) the reference records the change names or freezes, `FOR SHARE`, each taken once, by kind
(section, species, breed, specimen type, unit, choice list, choice value) and ascending id within a
kind (`catalog.revisions.References`). A newly chosen section, species, specimen type, unit or list
is locked and checked at step 5, after the test and the component, in the same pass the freeze
reads from; creating a test starts at step 5. A change that corrects one reference record, or adds
a value to a list, takes only that record `FOR UPDATE`. A record found to be needed after the locks
are held, out of order, is not locked: the change is refused with the stale-form message. A row
lock compatible with its holder's still queues behind an earlier waiter, so this single order, not
the lock modes, is what keeps ordinary changes from deadlocking; a deadlock or serialization
failure PostgreSQL still raises (raw SQL, a migration) is answered on the page with the stale-form
message, keeping what was typed, never as a server error.

A `Panel` (`catalog.panel_models`, `catalog.panels`) is a named set of tests with a code that never
changes and the species it is offered for (none: every species), kept by the catalog keepers.
Every change to its name, tests or species freezes a `PanelRevision` (schema
`vl.panel-revision/1`: the panel, its tests and its species by id and code with their names as
read under lock) that becomes `Panel.current_revision`; retiring or reactivating it alone writes
none. A panel change takes the account, the panel `FOR UPDATE`, the tests it names `FOR SHARE` in
ascending id, then the species `FOR SHARE` (step 5); ordering a panel takes the panel `FOR SHARE`
before its tests. No service takes a panel after a test. The database
(`catalog/migrations/0008_panel_rules.py`) refuses a change of a panel's id or code, its deletion,
any change to a revision, and a current revision that is not its own newest one.

Ordering asks `catalog.selectors.orderable_tests(species=, specimen_type=)` (active tests offered
for the species, or for every species when they name none, that accept the specimen type and
report an active component) and `test_applies` for one test. A species or specimen type is matched
as given, active or retired: whether a new order may be placed on a retired one is the ordering
item's rule. That a newly chosen section, species, specimen type, unit or list is active is a rule
of the services, decided under a lock on that record, as for species and breeds; the database
enforces identity and consistency, not that workflow state. The database
(`catalog/migrations/0004_test_catalog_rules.py`) refuses a change of these records' ids and codes,
of a component's test, kind or choice list and of a choice value's list, any deletion, any change
to a revision, a current revision that is another test's, earlier, or none, and, at commit, a test
that does not point at its newest revision. Unapplying 0004 or 0003 is refused while any of these
tables holds a row or any audit event of a test, component, list or value exists; an empty
database unapplies cleanly. Each guard first locks those tables `ACCESS EXCLUSIVE`, so a
transaction still writing to them is waited for and what it commits is counted, and the lock lasts
until the drop. A component's unit is one of the laboratory's units, never free text;
a seed or an import names it by its exact symbol, refused when unknown or retired
(`catalog.units.unit_for_symbol`). Decimal places and print orders are whole numbers: a fractional
one is refused, never rounded. A choice list's values are not part of a revision: a value added is
offered at once, and a result will keep the value it chose.

## Catalog CSV files

The format moves the current setup by local code, breed name within a species (PostgreSQL
`lower`) and exact unit symbol. Each file has one versioned shape. A test row includes all
components, including retired ones. New tests freeze the supplied lines together in their first
revision. Intervals with the same subject and first day use their occurrence in creation order
to retain withdrawn records alongside replacements. Ended or withdrawn rows can name retired
records, but the component unit and overlap checks still apply. Earlier revisions and history
stay in the source installation. [Operator workflow](workflows.md#catalog-csv-files)

A preview runs the same domain services as confirmation, inside a transaction rolled back after
the reading. Both hold the acting account, then the catalog import advisory lock (19581, 0),
then the targets and dependencies of the whole file in the catalog order above, including
unchanged rows. The advisory lock orders imports even where the target records do not yet exist.
Single-record changes still take their own row locks and new codes have database uniqueness
checks. Confirmation checks a signed, expiring claim of the actor, kind, file digest and locked
reading before the first change. All row events and the summary commit together. The original
file travels back in the form and is discarded. [Import](../catalog/importing.py),
[locks](../catalog/csv_state.py), [format](../catalog/csv_format.py)

## Code maps

A code map (`terminology.models.CodeMap`) says that from its first day (`valid_from`) until its end
(`valid_to`, the first day it no longer applies; none while it has no end) the laboratory's record
of a kind with a local code is written as a code in a code system, with that system's display text
and the release the code comes from. It points at the record by code, not by key, so it can be
loaded before or after the record and survives the record's retirement. A breed, a test component
and a result choice are identified within the record they belong to (`DOG/BEAGLE`, `CBC/WBC`,
`POS-NEG/POS`): `terminology.local_codes.local_code` and `local_key` are the one place that form is
built and read. A breed without a code cannot be mapped until it is given one. Organisms are a kind
already; their list arrives with organisms. The product ships no codes of any external terminology:
the laboratory enters them under its own licences, and the demonstration's maps use invented codes
in a system named as invented, marked as demonstration values wherever shown.

At most one map of a key (kind, local code, system; systems compared with PostgreSQL's `lower`) is
in use on any day. There is no row to lock for a key, so `terminology.services` takes a
transaction-level advisory lock (namespace 19580; the second key is the key's bucket, the low four
bits of its `hashtext`, one of 16, so a transaction holds at most 16 such locks however large a
file) and decides under it; the database's trigger (`terminology/migrations/0001_initial.py`) takes the same
lock and repeats the check, so two overlapping maps saved at once are decided one after the other.
Both refuse at an isolation stricter than READ COMMITTED. Lock order, in every change of the app:
the acting account, the advisory locks of the keys' buckets in ascending order, then the map rows. Nothing
of `animals` or `catalog` is locked: the pages read those records through their selectors
(`every_*`) and decide nothing from them. A CSV import takes the account and the bucket of every key
of its file before its first row, so its rows take nothing out of order, and compares a signed claim of what
its preview saw under those locks.

The application never deletes a map. What it points at and its first day never change; its code,
display text, release and note are corrected with a reason, and a correction applies to every day
the map is in use, days already past included; an end given to a saved map, or moved, is today or
later by the laboratory's day, moves only until it is reached, and is never removed. A new map may
have both days past, to load the laboratory's earlier maps. The database refuses a row deletion
and the other changes on any path, conservatively by a day where the rule depends on the date.
`reset_demo`, and the test runner's flush, empty the table with `TRUNCATE`, which fires no row
trigger: that is the one way maps leave the database. Unapplying the migration is refused while
any map, or any audit event of a map or of an import, exists.

A message built later asks `terminology.selectors.code_for(kind, local_code, system=, on=)` (or
`code_for_record(record, system=, on=)`) and records the map's code, display text and release.

## Reference intervals

A `ReferenceInterval` (`catalog.interval_models`, `catalog.intervals`) belongs to a numeric
component and a species, and may set a sex, an age range in days (from, included, to under,
excluded; the unit typed is kept for showing it, a month being 30.4375 days and a year 365.25 as in
`animals.vocabulary`) and a breed of that species. Its limits are PostgreSQL `numeric` with no fixed
scale, so `0.50` is kept and printed as typed and compares equal to `0.5`. Its unit is the
component's when saved, and the component's unit does not change while one of its intervals has
not ended. Adding one requires a claim of the unit the limits were typed or written for
(`catalog.intervals.UnitShown`: the unit record and the revision of its wording, as the add form
showed them; `UnitWritten`: the symbol a file's limits are for, as the demonstration seed states),
compared under the locks with the component's unit as it now stands: any difference saves
nothing and says what the unit now is. It is in use from `valid_from` until `valid_to`, the first day it no longer applies.
Results ask one question, `catalog.selectors.interval_for(component, species=, sex=, age_days=,
breed=, on=)`, which returns the single interval that applies or none: the most specific match by
the tuple (breed set, age range set, sex level), with Male and Female covering castrated and spayed
animals and an unknown sex, age or breed matching only intervals that leave it open. Two intervals
that would match one subject on one day with equal specificity are refused when saved, holding the
component's row `FOR NO KEY UPDATE`; a database trigger repeats the check under the same lock, so
two saves at once are decided one after the other, whatever path makes them. The interval services
take the catalog's one lock order: adding one takes the component (step 3), then the intervals of
that component and species it compares with, ascending id (step 4), then the species, the breed and
the unit `FOR SHARE` (step 5); correcting one takes the component, then those intervals; neither
takes a reference record before the component. What an interval
applies to, its limits, unit and first day never change and no interval is deleted
(`catalog/migrations/0006_reference_interval_rules.py`): only the source text is corrected and an
end given, today or later, so ending is the only way an interval stops applying and a result that
names one always finds it. "Today" is the laboratory's day in the `TIME_ZONE` setting
(`catalog.intervals.today`), whatever zone is active on the thread. The database has no laboratory
clock: it reads the UTC date, `(now() AT TIME ZONE 'UTC')::date`, which no session's time zone
moves and which is within a day of any laboratory's, so its rules are conservative where the
services are exact: it refuses an end set earlier than the UTC date's yesterday, a change to an
end on its tomorrow or earlier, and a component's unit change while an interval has no end or one
later than its yesterday, and so may refuse for up to a day what the services allow; the services
turn each such refusal into a message on the field. The services, the equal-match trigger and the
component's unit check (service and trigger) refuse at an isolation stricter than READ COMMITTED (the rule of
`core.preferences`), where a check under a lock reads a snapshot older than the lock. Every change
goes through the services: a direct SQL update is not a supported correction, and it neither
advances an interval's revision nor records an audit event. A result copies the limits and unit it was compared with. The product
ships no intervals ([open decision](roadmap.md#open-decisions) 2); the demonstration's carry
`is_demo`, and every page that shows one says "Demonstration values".

## Method register

The register is staff-only. A supervisor records a method for one test. Approval needs a
supervisor or pathologist who took no part in writing the method or managing its evidence.
The transaction records the approver, the instant and the corresponding local day, retires
any previous approval and freezes a new test revision. An order keeps its revision's method
even after retirement. A correction to an approved description needs a reason and preserves
the earlier values. Evidence files belong to the evidence record and are added only in its
creation transaction. The attachments service rechecks current account access for reads and
changes. Withdrawn files are retained and restricted to supervisors and administrators.

All register changes take the test for update before its methods, including the first method.
Approval takes reference locks only after the method locks. PostgreSQL enforces one approved
method per test, protects the history, checks correction details and prevents a revision
from naming a different test's method. A revision written without a method by a predecessor
process during deployment inherits the then-approved method under the test lock. See
[Introduce the method register](operations.md#introduce-the-method-register) for the deployment
sequence, ordering interruption and reverse migration limits.

A newly sealed demonstration dates its synthetic BVDV-PCR method and evidence before the two
historical monthly indicator orders. Only this initial transaction can use that fixed approval
time, 120 days before the database transaction. The ordinary approval date rule applies on
subsequent runs and in every working laboratory.

## Animals and record numbers

An animal (`animals.models.Animal`) belongs to one client organization for good and is numbered
`AN-000123` when it is recorded. Numbers come from `core.numbering`: each app keeps a counter table
(a `Counter` subclass, `AnimalNumberCounter` here), and `next_number` adds one to the series' row
and returns it under the row's lock, in the transaction that saves the record. Concurrent creations
queue on that row and each reads the last committed value, so a number is never given twice, and a
save that rolls back returns its number, so failures leave no gap. A database trigger
(`core.numbering.counter_rules_sql`) refuses lowering or deleting a counter. The accession number
uses the same function with its own counter keyed by year (below).

An identifier (`AnimalIdentifier`) is a scheme and a value stored exactly as written, apart from
surrounding spaces (as every text field), with a matching key in `value_key` for search, the
duplicate check and the same-animal uniqueness. The key is the application's rule, computed in one
function (`animals.models.identifier_key`) and nowhere else: Unicode NFKC normalization, case
folding (`str.casefold`, normalized again), then only the characters `str.isalnum()` accepts. So
`ß` and `ẞ` match, composed and decomposed accents match, full-width digits match ASCII digits,
digits of another script stay distinct, `Ø 17` and `Æ 17` are two identifiers, and spaces,
hyphens, slashes and other punctuation are ignored (`985 112-003` and `985112003` are one). A value
whose key is empty is refused: an identifier needs at least one letter or digit, of any script.
The model writes the key on every save (and on `bulk_create`); the services and forms use the same
function, and identifier search matches the key only, so a query without a letter or digit matches
no identifier. The database does not classify Unicode: it checks only that the key is not empty,
and its uniqueness per animal and scheme among active identifiers. By design, a row written with
raw SQL can carry a key that does not match its value; so can one written by Django paths that are
not the application's (`queryset.update`, `bulk_update`, upserts, or a `save(update_fields=...)`
that leaves the key out). A full `save()` always writes the key for the value, and restores it
after such a write. Check constraints hold an official animal
identification number to 15 ASCII digits and a microchip number to 9 to 15, spaces between them
allowed (APHIS Official Animal Identification Device Standards v3.1, Table 1; the NAHLN HL7
Implementation Guide v5.0, PID-3, allows any number of identifier systems for one animal).

Every change that can change who holds an identifier (creating an animal, adding an identifier,
deactivating or reactivating an identifier, deactivating or reactivating an animal) takes the
organization's identifier lock (`hold_identifiers`, an advisory lock) before it reads anything, so
the holders of every identifier it saves are read as one consistent state. Before saving or
reactivating an identifier, or reactivating an animal, `animals.services` looks under that lock
for other active animals of the organization holding it. When there are any, the service raises
`DuplicateIdentifier` with a token signed with `django.core.signing` (its own salt) over what the
notice shows: the acting account, the organization, the animal (or "new"), and each identifier's
scheme, matching key and the sorted ids of its holders. The page carries the token; a confirmed
save sends it back, and the service recomputes the same facts under the lock. The confirmation
counts only when the token verifies and every fact is equal: a changed value or scheme, a holder
added or gone, another account's or animal's token, or a forged or missing one shows the notice
again with the box cleared and saves nothing. The audit event names the holders the verified token
named. Yes-or-no inputs to the services (`is_active`, `confirm_duplicates`) must be real booleans.

Triggers in `animals/migrations/0004_animal_database_rules.py` refuse changing an animal's id,
number or organization, a breed of another species, changing an identifier's id, animal, scheme or
value, and deleting either: they are deactivated. Species and breeds keep their ids the same way
(0005). Applying 0004 over animals whose breed is of another species refuses and names how many.
Unapplying 0005, 0004 or 0003 refuses while any animal, identifier or audit event of one exists,
since the events would attach to the animals recorded after it is applied again; the refusal is
the last operation of each, so it runs first on the way down and stops before any rule is dropped.
Each of these checks first locks the animal and identifier tables `ACCESS EXCLUSIVE`
(`animals/migration_rules.py`), so a transaction writing to them has committed before the count
and none writes until the migration commits. The owner's name is personal data and stays out of
audit payloads; the history says only that it changed.

`animals.selectors` gives other apps what they need without reaching into the models:
`offered_animals` (an organization's active animals, plus those a record already names),
`search_animals` (name, number or identifier), `identifier_holders` and `client_animals`.
`animals.vocabulary.age_at` gives an animal's age on a day from its date of birth or from an
estimated age and the day it was given; a record that copies the age at collection uses it.
`create_animal` runs inside a caller's transaction, so a page that records animals with another
record creates them in its own change.

## Accessions

An accession (`accessions.models.Accession`) is the laboratory's record of one submission. It is
numbered when the receipt commits: `accessions.numbering.take_number` reads the prefix an
administrator set (`AccessionSettings`, one row that the first receipt or prefix change makes, held
FOR SHARE so every prefix change, the first included, waits for a receipt that read the old one)
and takes the next sequence of the year of receipt from `AccessionCounter` (`core.numbering`, keyed
by the four-digit year). A receipt that rolls back issues nothing, so numbers have no gaps. The
number is `{prefix}{YY}-{NNNNNN}` (open decision 1), exactly as `format_number` writes it (the
database refuses any other padding); unique (`year`, `sequence`) means a prefix change can never
repeat a sequence. A cancelled accession keeps its number. The number gives each submission an
identification that never changes or repeats, which is the part of ISO/IEC 17025:2017 §7.4.2
(unambiguous identification of test items, as reproduced in the FDA and Vet-LIRN white paper of
2022-08-15) this record supports; specimens extend it with their own item.

Every date an accession decides by is the laboratory's (`accessions.days`, `settings.TIME_ZONE`
named explicitly, whatever zone a thread has active): the numbering year, a collection not after
the day of receipt, a day that has not come yet, and the list's received-from and received-to
days. A receipt time typed in an hour clocks repeat takes the occurrence nearer to now among those
that have come; the page's default keeps the exact instant it showed.

Each subject names one animal, group or external pool. At most one group can be named on an accession.
A group has a permanent number and client. Its premises must be one of that client’s sites of kind
premises. A receipt rechecks its signed selection after holding the clients, premises, species and
group. The subject keeps the name, number, species, kind, production class and premises details
from that reading. The database verifies that copy and keeps it fixed. Three nullable
`numeric(19,0)` counts distinguish a blank from zero. Corrections keep the earlier counts, actor
and reason. The service and database both check each count against a known group size.

Group names are not unique: creating a group, or an edit that leaves it active under another name
or premises or makes it active again, looks for other active groups of the organization with the
same name (`animals.group_selectors.name_key`: NFKC, case folded, spaces collapsed) at the same
premises. Every change to a group first takes the organization's group-name lock
(`animals.groups.hold_group_names`, an advisory lock, after the acting account and before any row
lock), so those groups are read as one consistent state. When there are any, the service raises
`DuplicateGroup` with a token signed (its own salt) over the acting account, organization,
premises, group, name key and the sorted ids of the groups shown, and saves only when a confirmed
save sends back a token whose facts still hold; the audit event names the groups confirmed.

A report with a group and no pool uses format 2. It adds a list of groups, records counts as decimal strings
or null and refers to the group on a specimen by its place on the accession. Ordinary animal reports
keep format 1. Both pages and PDFs read the released copy, including the group’s original
premises details, independently of the current register.

A list received together has an immutable link between each reference, subject and original
specimen. Tube numbers stay local to the accession. Preview runs the receipt, specimen and
ordering services inside a transaction that rolls back. Receipt checks the signed preview
against the same input and current records under lock, then commits every row and its audit
events together. A unique receipt nonce prevents concurrent reuse. Entering a column uses
normal result entry for each order in one transaction. Completion and review remain per order.

Reports for those lists without pools use format 3. Each animal carries its receipt reference and original
specimen code. The table groups results only while that specimen belongs to that animal.
Later and reassigned specimens retain their separate detail. Released copies are never rebuilt.

An external pool has a separate accession subject and one received specimen. Membership
revisions keep the ordered links to the individual specimens and their original subjects.
A correction takes the accession, subjects, specimens and orders in that order. The database
advances the specimen and open order revisions together so an earlier order, result or review
form cannot silently apply to a different list. The test revision holds the laboratory's
optional `pool_member_limit`. Missing means no new pool order. The first saved result on the
pool or any report release closes membership corrections.

Format 4 adds `pools` to copies that include a pool. Each pool lists its external number,
species, membership revision and ordered specimen and animal references, including original
receipt references when present. The pool specimen refers to the pool by subject place and
keeps its own orders. The copies contain no staff-only reasons for corrections.

Each individual animal subject points at the animal
and keeps a copy of its species, breed and sex and of the basis of its age (the date of birth, or
the estimated age, unit and the day it was given) as the animal's record gave them at receipt. The
age at collection (`age_days`, exact to six decimal places, `age_text`) is always worked from that
copied basis with `animals.vocabulary.age_at`; a corrected collection date works it again, and
refuses a date before the copied date of birth. A later change to the animal never changes an
accession already received. `accessions.selectors.accession_subjects` is how later apps read an
accession’s subjects. Receipt adds individual and group subjects. Recording an external pool
adds only its own subject.

`accessions.services.receive_accession` takes its locks in the order `animals.services` documents:
the acting account and the account named as receiver, held as an actor is (`hold_actors` and
`scope`, which `create_animal` reuses), the identifier lock of each organization a new animal goes under
(with or without identifiers, as `create_animal` takes it), the submitting, owner and bill-to organizations, the site and veterinarian
and the chosen animals FOR SHARE, then a chosen group’s species and group FOR SHARE, the numbering settings, the accession counter, and then each new
animal through `create_animal` (its species and breed, the animal counter), with the owner's name
and the day of an estimate taken from the submission. All of the services' use of
`animals.services` is in `accessions/animal_records.py`. A new animal whose identifier another
animal of its organization holds is confirmed per animal: `create_animal` raises
`DuplicateIdentifier` with a token it signs over what the notice shows, the receipt page carries
that token in the animal's row and sends it back with "save anyway", and the service counts it only
when the same facts hold under the organization's identifier lock. Two new animals of one
organization with the same identifier are refused on the receipt itself. The animal choice and the
list search match animals with `animals.selectors.search_animals`. Counters are taken in the order of their
tables' names. Service arguments are typed at the boundary (a flag is a bool, a revision or id a
whole number, an iterable is read once). Corrections (`correct_accession`) and cancellation
(`cancel_accession`) need a reason and the record's revision; the status is changed only by
services and has room for the values later items add. That a newly chosen party or animal is
active is the services' rule, checked under lock.

Triggers in `accessions/migrations/0002_accession_database_rules.py` refuse changing a row's id,
the number, year, sequence or submitting organization, a site or veterinarian of another
organization, a subject whose copied species is not its animal's or whose animal is neither the
submitter's nor the owner's (read with the accession held FOR SHARE, so a subject and an owner
correction never both commit), changing the copy a subject took, a cancellation that changes
anything but the cancellation fields, any change to a cancelled accession, and deleting accessions,
subjects or the settings. Reversing either migration is refused, after it holds every table of the
app, while any of their rows or any audit event of an accession object exists. Each migration is
its own transaction and a guard sees only its own app's records, so a refused unapply on a path
down across two apps (through animals or clients) can already have unapplied a migration of the
other app: nothing of this app is dropped, and the refusal tells the operator to run
`manage.py migrate`, which applies the rest again.

An accession's collection premises (`collection_premises`) is a client site of kind premises of the
submitting or the owner organization. A site of kind premises can carry a premises identification
number and a location identifier; `clients/premises.py` is the one place their text is classified
(ASCII letters and digits in capitals, no O or I outside a leading State or Tribal code, and the
PIN's check character, ISO 7064 MOD 37,36 as the APHIS technical reference works it), and the
database checks only their shape, that only a premises site has them, and that each is unique among
one organization's active sites (two organizations may record the same premises, as a farm and the
producer who leases it). The receipt and a correction hold the submitting site and the collection
premises FOR SHARE together, by ascending id, after the organizations; a site's change takes the
site FOR UPDATE, so a change of its kind or status and a receipt naming it wait for each other. The
trigger of `accessions/migrations/0021_collection_premises_rules.py` checks the premises, read FOR
SHARE, when it is chosen or changed and when the owner changes; a site taken out of kind premises
or deactivated later stays on the accessions that name it. The receipt and correction forms carry a
signed claim of the name and numbers each premises option showed, and the service compares the
chosen one under its lock (as specimens do for a type's name), since the report prints them.
`accessions.selectors.collection_premises`
is what a report prints: the site's name and its numbers as the site holds them, and whether they
are the demonstration's invented ones (`ClientSite.premises_demo`, set only by the seed; a number a
person changes is marked as replaced, and the site's mark goes once no number the seed wrote is
stored). The options and their claim come from one reading of the sites (`accessions.forms.DrawnOnce`).
A correction's history keeps the premises' name and organization as they read then. A site an
accession names, as its submitting site or collection premises, is never moved to another
organization (trigger `accessions_named_site_stays`, migration 0021, which also refuses to install
over stored accessions that break the rule).

Every accession service that writes refuses to run at an isolation stricter than READ COMMITTED
(the frame's rule, `core.preferences.WRITABLE_ISOLATION`): its decisions rest on rows read under
lock, which only READ COMMITTED reads as they stand once the lock is held. The database's subject
rule and owner-change rule refuse the same, so a subject and an owner correction cannot both
commit from older snapshots.

The veterinarian's licence number and the owner's name stay out of audit payloads: the history
records that they were given or changed. The clinical history and the reasons are recorded as
written, so their earlier wording stays in the history; their help asks people not to repeat a
person's name or contact details there. The receipt time is kept in the history to the
microsecond.

### Specimens

A received specimen (`accessions.specimen_models.Specimen`) is one specimen of one of its accession's
animals: its type (`catalog.SpecimenType`, chosen from `catalog.selectors.offered_specimen_types`;
a retired type a specimen holds stays), the number of containers, its own collection date only
where it differs from the accession's, the coolant as found and the container problems on arrival,
and the receipt decision: pending, accepted, accepted with a deviation (the text, whether the
client was consulted and asked for testing to go ahead, and the statement the report prints) or
rejected with a `RejectionReason` and a note. Its identifier is the accession number, a hyphen and
its place (`accessions.numbering.format_specimen_code`). The records support ISO/IEC 17025:2017 §7.4.2 and §7.4.3, as reproduced in the FDA and
Vet-LIRN white paper (2022-08-15); they record what the laboratory did.

`accessions.specimens` holds the acting account, refuses an isolation stricter than READ
COMMITTED, then takes its locks in one order after the accession's: the accession FOR UPDATE (so a
cancellation or a correction of the accession and a specimen change take turns, and the next place
is read under that lock), the specimen FOR UPDATE, then the specimen type (the catalog's last
step) and the rejection reason FOR SHARE, so retiring or rewording either waits for the change. A
place is the next after the highest given, issued when the transaction commits; with no deletion
it is never given again. A form carries a signed claim of the type's name and the reason's
wording it showed, and of the accession's collection date beside a date given, which the service
compares under those locks. Each drawing builds the option labels and signed wording from the
same rows. A difference at save time keeps the typing on the page. After a session limit, the
form clears a date or selection whose original meaning it cannot confirm and asks for it again.
A correction of the accession calls `accessions.specimens.follow_accession_correction` under the
accession's lock: it refuses a day of receipt before a specimen's own collection date, and clears
an own date the corrected collection date now equals, taking those specimens FOR UPDATE after the
accession. A deadlock or serialization failure is answered as a stale form.
Corrections need a reason and the specimen's revision; the history keeps every earlier value, and
the deviation, statement and notes as written. `accessions.specimen_selectors` gives the next items
an accession's specimens, those that may take tests (`orderable_specimens`), and what a report
lists (`rejected_specimens`, `deviation_statements`).

Triggers in `accessions/migrations/0004_specimen_database_rules.py` keep a specimen's id,
accession, place, identifier and creator, refuse a new specimen whose identifier is not its
accession's number and place or whose place is not after every place given, a specimen of another
accession's animal, any specimen written on a cancelled accession (read under the accession's row
lock), a rejection reason's code change, and deleting either; they refuse at a stricter isolation
too. Model constraints keep each decision complete. Reversing migration 0003 or 0004 is refused,
after it holds both tables, while any specimen, rejection reason or audit event of one exists.

### Derived specimens

A derived specimen is a `Specimen` with a parent in the same table. This keeps one specimen
identity for lineage, catalog matching and ordered tests. Its subject and accession match the
parent. Its own catalog type describes the material used for testing. Its kind is one of aliquot,
tissue cassette, tissue block, slide, culture isolate or nucleic acid extract. It has a date made.
The received ancestor owns the receipt facts, decision and any deviation statement. Acceptance
with or without a deviation permits derivation. A specimen with descendants keeps its animal
and remains testable. Dates made run from the day of receipt through today in the laboratory's
time zone. A correction must preserve the order of receipt and preparation throughout the family.
Cancelling the accession freezes the whole family.

`accessions.derived` locks the actor, accession, parent and, for a correction, the child before
checking the catalog type. Under the accession lock the next child takes the next number under
that parent. Identifiers can nest within the specimen identifier's 40-character limit. Database
rules keep the parent, animal relationship, identifier and sibling place consistent. Derived
specimens take orders through the existing specimen foreign key. The catalog matches the derived
specimen's type and its accession subject's species. Each specimen has its own orders.

Report callers authorize the reader, then call
`accessions.specimen_selectors.specimens_with_lineage(accession)` with an accession or its ID.
It returns one entry per specimen in numeric, depth-first order, with each parent before its
children. Each entry has the `specimen`, a tuple of `ancestors` from the received specimen to
the immediate parent, and a tuple of direct `children`. One query reads the family and its
display fields regardless of depth.

### Ordered tests

An order (`accessions.order_models.OrderedTest`) is one catalog test on one specimen. It keeps the
test's revision current when it was ordered (`catalog.TestRevision`), its priority (routine or
STAT), who asked (the submitter, the laboratory or an add-on requester), and, when the test is not one of
`catalog.selectors.orderable_tests` for the animal's species as copied on the accession and the
specimen's type, the reason given. Its status is ordered, in progress, complete, reviewed or
cancelled; ordering sets ordered, cancelling (before any result) sets cancelled, and the results
and review items set the rest. A partial unique index keeps one order of a test per specimen that
is not cancelled; the service turns a collision into a message.

`accessions.orders` holds the acting account, refuses an isolation stricter than READ COMMITTED,
then locks in one order fitted after the accession's and into the catalog's: the accession FOR
UPDATE (so ordering, cancelling, a specimen change and a cancellation or correction of the
accession take turns, and the accession's orders are read under it), the specimen FOR SHARE when
ordering (only on a specimen `accessions.specimen_selectors.orderable_specimens` returns) or the
order FOR UPDATE when cancelling, then the tests FOR SHARE in ascending id (the catalog's step 2),
then all their methods FOR SHARE in ascending id (step 2a), then their sections FOR SHARE
(step 5). After checking the signed revision numbers, both order paths require an approval
effective on the laboratory's day and named by each test's current revision. Missing approval
or a retired section blocks the whole selection even with an outside reason. The order
form is drawn in one reading (`core.concurrency.one_reading`): the specimen, the tests offered and
a signed claim of the specimen's revision and each offered test's revision number, worked out from
the tests drawn. The kept-typing store holds one revision number, so the copy keeps a 31-bit
digest of the claim as its `kept_revision`. A different digest on recovery flags a stale copy.
Two different claims can share a digest, in which case recovery misses the change. The service
still checks the specimen and selected test revisions from the submitted signed claim under lock.

`accessions.orders.order_panel` orders every test of a panel on one specimen in one transaction, or
none. After the specimen it takes the panel `FOR SHARE` and reads its tests from the panel's current
revision, which must be the one the form showed; the panel must be active and offered for the
animal's species. Each test is then judged by the same rule as `order_tests`: a retired test, one
that reports nothing or one of a retired section refuses the panel, a test outside the catalog's
rule for this species and specimen type needs the reason, and a test already open on the specimen
refuses the panel (the person cancels it or orders the other tests singly). Each order keeps the
panel revision it came from (`OrderedTest.panel_revision`, fixed once saved and required to list
the order's test: `accessions/migrations/0032_order_panel_rules.py`) and is cancelled on its own.
Reversing 0031 or 0032 is refused while any accessions record or its history exists, as for the
app's other migrations, so a way down never leaves the accessions app part-applied.

An explicit add-on requires one immutable `AddOnRequest` per order. The ordering account and
placement time identify the staff member's sufficiency check. They are shared across the
tests placed together. The requester’s name stays on the staff record, outside audit payloads,
reports and notices. The signed offer binds the specimen and accession, every order's ID,
revision and status, the current released version and any open amendment. Under the accession
lock the service compares the same state before saving the orders, requests and audit entries.
Migration 0053 requires the request at commit, preserves the original order classification
and checks chronology in both directions, including on a receipt correction.

The accession's status follows its orders from one function, `follow_orders`, called in every
order change's transaction under the accession's lock: received while no order has results, in
progress once one has; a change takes a new accession revision and its own audit event. A specimen
correction that would reject the specimen or change its type or animal is refused while it has an
order that is not cancelled (`refuse_change_with_orders`).

`accessions.order_selectors` gives the next items a section's worklist (`section_worklist`, open
orders on accessions that are not cancelled, STAT first and then the oldest received, sorted by
priority and then receipt as a row value, with the days since receipt worked out in SQL in the
laboratory's zone; the test is sorted and searched by the name and code frozen in the revision), an accession's and a specimen's
orders (`accession_orders`, `specimen_orders`), and one order with the result lines its frozen
revision lists in print order (`order_for_entry`). Triggers in
`accessions/migrations/0006_ordered_test_database_rules.py` keep an order's test, revision,
specimen, accession, reason and creator, keep a cancelled order as cancelled, refuse an order on a
cancelled accession or on a specimen that is not accepted (reading each under a row lock), refuse
rejecting a specimen with such an order, refuse deletion and refuse a stricter isolation. Reversing
migration 0005 or 0006 is refused while any record of the accessions app or its history exists.

### Official paperwork

A test revision can hold an official form designation, edition, required fields and an
inclusive calendar-day limit. Ordinary revisions keep their earlier shape. Only a revision
that removes official status names the preceding official revision. This prevents an older
catalog writer from silently dropping a requirement. The software supplies no standard
form, deadline or set of required administrative fields.

An accession may receive declarations for individual animals before any specimens are
ordered. The receiver records the copy's serial, draw date and administrative facts.
A correction links to the last copy and records the reason. The accession lock serializes
these changes with order placement. Placement checks the revision and declaration that
staff saw under the existing test and section locks. An issued form stays attached to
its order even after cancellation. Only the form number, edition and serial are added to
the report. PostgreSQL checks the new version against those identifiers and the animal
on the order. No release or revision is rewritten.

Apply catalog 0014, accessions 0057 and reports 0012 together. Before enabling any official
test, drain previous web processes and workers, including catalog writers, receipt and
correction handlers, order writers and report builders. Keep all of them on a version
that understands official forms while any official history exists. Database checks can
reject a write by an older process. They do not make a mixed deployment safe. Preserve
history with a forward fix. After a refused reverse, run `python manage.py migrate` to
restore any other migrations already removed.

### Identifiers from other systems

`external_ids.ExternalIdentifier` holds a number another system gives one of the laboratory's
records, with its `ExternalSystem` (the laboratory's list: a code that never changes, a name, the
scheme, active). It points at its record through one of three foreign keys (`accession`, `animal`,
`specimen`), the one its `kind` names; a check holds that exactly that one is set, and the records
are never deleted, so no cascade reaches an identifier. The value is kept as written without
surrounding spaces (a control, formatting, line or paragraph separator character anywhere, at an
edge too, is refused before anything is trimmed), at most 200 characters, beside a key computed in
Python (`external_ids.identifiers.identifier_key`: NFKC, case folding, spaces removed, punctuation
kept) of at most 600, since folding and NFKC can spell one character out as several. Among identifiers that have not ended, a partial unique index on (system, kind,
key) holds that one system gives a key to one record of each kind. These are separate from the
animal's own identifiers (`animals.AnimalIdentifier`), which have their own matching rules.

`external_ids.services` holds the acting account, refuses an isolation stricter than READ
COMMITTED, then locks the record in its own app's order (an accession FOR UPDATE; a specimen's
accession FOR UPDATE, then the specimen FOR SHARE; an animal FOR SHARE), then the system FOR
UPDATE, under which every change that can alter who holds a value of that system (add, correct,
end) reads the holders, then the identifier FOR UPDATE. A change to a system takes only that
system. The roles that change the record change its identifiers: the receipt roles for accessions
and specimens, the animal keepers for animals. A cancelled accession and its specimens, and an
inactive animal, take no new or corrected identifier; one may still be ended, which frees its
value for the right record. The add form carries a signed claim of the system's name and scheme it
showed, worked out from the same reading as the list it draws, compared under the system's lock.
Correcting and ending post the identifier's shown revision (`ExternalIdentifier.shown_revision`:
its own revision plus its system's, less one), so a system renamed or reworded since the page was
drawn refuses the change as changed; the forms name it in `kept_revision`, so typing given back
after a session limit is checked against what the person saw, as the system's edit form is.
Seeded values carry a fixed `demonstration` flag and are marked as such wherever they are shown. The history keeps the value as written, as it keeps an
accession's client reference; the value is never written to a log or a title.

The accession and animal lists find a record by such a value through search hooks this app
registers (`accessions.selectors.ACCESSION_SEARCHES`, `animals.selectors.ANIMAL_SEARCHES`): each
adds one `IN (subquery)` to the list's query. `external_ids.selectors.identifier_carriers` answers
which record carries a value of a system, `record_identifiers` which identifiers a record carries,
and `search_specimens` finds specimens. Find lists current identifiers before ended ones under
any column sort (`ExternalIdentifier.current_first`), and with a system chosen and nothing typed
lists every identifier of that system. Their times are shown in the laboratory's zone whatever
zone is active on the thread (the `lab_zone` filter). Triggers in
`external_ids/migrations/0001_external_identifiers.py` keep an identifier's system, kind, record and
creator, freeze an ended identifier, refuse a new or corrected identifier on a cancelled accession
or its specimens (read under the accession's row lock), keep a system's code, refuse deleting
either and refuse at a stricter isolation. Reversing the migration is refused, after it holds both
tables, while any system, identifier or audit event of one exists.

### Specimen labels

`labels.services.print_labels` prints an accession's specimens at the laboratory's label size
(`LabelSettings`, one row that `labels.0001` makes at 2 × 1 inches, revision 1, and `reset_demo`
makes again; a form posts the stored revision; the page calls the size the default until the
history holds a save) and records a `LabelPrint`
with its `PrintedSpecimen` rows and an audit event (who, when, the identifiers, the copies, the
number of labels and the size; no animal name and nothing of a person). The PDF is drawn on request
and not stored: one page per label, laid out by `labels.layout` (the Code 128 barcode across the
bottom, the QR code beside the text, both holding the identifier only, each refused when its modules
would print too small) and drawn by `labels.render` with ReportLab in its invariant mode, so the same
labels give the same bytes. Text a font cannot draw as written is decided by one function
(`labels.fonts.drawable`); the label prints the animal's number or the type's code in its place. A
rejected specimen and the specimens of a cancelled accession take no label.

A print takes its locks after the accessions app's order: the acting account; the label size's
advisory lock shared, then its row FOR SHARE when one was saved (setting the size takes the lock
exclusive, so a save, the first included, waits for a print under way; then the row FOR UPDATE and
the accession numbering's settings FOR SHARE for the prefix the size must hold); the accession FOR SHARE (a cancellation, a correction and every
specimen change take it FOR UPDATE first, so none runs while a print decides, and two prints go
ahead together); the chosen specimens, their animals and their specimen types FOR SHARE. Under those
locks it reads the accession and the specimens with their animals and types again in one statement,
decides (on the accession, not rejected, accession not cancelled, the text the page showed), draws
the PDF from that reading and records the print and its audit event in the same transaction: a
rejection, cancellation, rename or size committed first means no label and no record, and one that
commits later comes after the print in the history. The print page carries a signed claim of the
size's revision, each specimen's revision and a digest of each label's text, computed from the
objects the page draws; on a difference no label is printed and nothing is recorded. A print names
how many specimens it has; in `labels/migrations/0002_label_database_rules.py` each printed
specimen must take the next place of its print up to that number, and a print refers to its item in
the last place through a foreign key checked at commit, so a print commits only complete and
nothing can be added to it afterwards. They also keep prints as recorded (no update, no
deletion), check by reading that each printed specimen belongs to the print's accession and carries
its identifier, keep the size row, and refuse at a stricter isolation. Reversing either labels
migration is refused while any label record or audit event of one exists.

Both codes are drawn in whole dots of a 203 dpi printer on its dot grid (`labels.layout.DOT`): a
barcode module of two or three dots, a QR code module of two or more. A size is saved only when the
codes and identifier line of an identifier of the usual shape fit (`labels.layout.SAMPLE_REST`: the
current prefix, the year, a six-digit sequence and a place up to 99); a longer identifier whose
codes do not fit is refused when printed. The tests read both codes back at 203 dpi at the smallest
such size. The PDF's bytes depend on nothing of the host: ReportLab's invariant date is set
whatever `SOURCE_DATE_EPOCH` says, and every ReportLab setting that changes the bytes
(`labels.pdf_settings.PINNED`) is pinned when `labels.fonts` is first imported, before a font is
registered or a label laid out, and again for each drawing; `std14Embed`, which ReportLab reads
when its font data is imported, is set through the object that keeps it. The text is clipped to its
box beside the QR code's quiet zone.

The Scan page (`labels.views.scan`) treats scanned text as untrusted: it trims the spaces around it,
looks the identifier up exactly, opens the specimen's page by its id, and gives one answer for
anything else. It sends `Permissions-Policy: camera=(self)` (every other page keeps the camera off)
and loads only `static/js/scan.js`, which uses the browser's own `BarcodeDetector` and says so where
the browser has none; the content security policy is unchanged.

### Results

A result (`results.models.Result`) is one line of an order: one per component of the order's
frozen test revision (`catalog.revisions.revision_components`), never the test as it is today. It
holds the value as typed, the qualifier (`<` or `>`), the number read from it exactly as a Decimal
(`results.values.read_number`, the one reading of typed numbers: ASCII digits, no rounding, no
decimal comma, exponent or plus sign, at most the component's decimal places), the choice and its
label as chosen, or the text; or the reason the line was not done. A number keeps what it was
judged against: the collection day and age in days, the reference interval found by
`results.intervals` (the one call to `catalog.selectors.interval_for`, with the subject as the
accession copied it on the specimen's collection day), its revision, limits, unit and
demonstration mark, the judgement (compared, no interval, or another unit: not compared) and the
flag. A qualified value is flagged only by what it says for certain. Every save of a line writes a
`ResultRevision` with the next number, holding every value field as it then was, who and when,
and from the second on the reason; the comment on an order (`OrderComment`) is audited with its
text before and after.

The same interval supplies optional critical limits. Each result revision keeps their scale and
the independent critical mark. The comparison uses the same unit and strict qualifier rules as
the ordinary flags. Upgrades leave earlier values unmarked. The staff queue and dashboard count
the same current marked revisions, excluding those on any call that still stands. The oldest
time is the save time of the earliest revision still on that list.

A call records the caller, recipient, method, time and read-back answer for one accession.
`results.calls` holds the actor, then the accession, any call being corrected, and the selected
orders, current results and exact revisions in key order within each table. It rejects changed
selections. A superseded revision can be given only if it was critical and its correction was
saved after the call time, or, on a correction, if the call already names it.
Corrections keep the caller and name the recorder and reason. A withdrawal supersedes the call
without carrying any lines. PostgreSQL preserves each version and checks the links at commit.
The audit event in the same transaction carries only identifiers. Neither a call nor its absence
changes a report or a release decision.

`results.services` holds the acting account, refuses an isolation stricter than READ COMMITTED,
then locks after `accessions.orders` and into the catalog's order, never going back up either: the
order's accession FOR UPDATE, its specimen FOR SHARE, the order FOR UPDATE, the order's results
FOR UPDATE, then the components of the lines saved FOR SHARE (catalog step 3, so an interval added
or ended for one waits), reference intervals read without locks, then units and choice values FOR
SHARE (step 5). Every save of results and the completion take a new order revision, which the
entry form carries; the form also claims the revision of each unit and choice value it showed,
compared under those locks for every line given (changed or not), first and whatever else is
wrong (the order closed, a line of another test, a form the page itself refuses, compared by
`compare_claims` under the same locks), with every refusal reported together. A page drawn again
after a refusal says what changed (the order closed or saved, a unit or value corrected or
retired, the comment changed) from its own final reading only (`services.from_reading`). The
comment has its own page and service (`save_comment`): it carries the comment's own revision,
locks the order as above and then the comment, stores the text with LF line endings and compares
after the same normalization; it changes neither the order's revision nor its status, and results
entry never writes it. The entry page's role check, data and claim
come from one reading; its form may post as many fields as the order's lines need
(`core.request_limits.FIELD_LIMITS`, read in process_view after authentication and before CSRF
parses the body, only for an entrant on an order that takes results, and up to a fixed cap). The
first save of results moves the
order to in progress and calls
`accessions.orders.follow_orders`; `complete_order` moves it to complete once every line has a
result, and the turnaround trigger records that first completion's instant in the same
transaction; each completion is also recorded (`OrderCompletion`: who and when), so the review
queue knows since when an order has waited. A reviewed order is refused.

Only a titre component adds a `titre` entry to the frozen test revision. It holds the ordered
dilution labels, optional cutoffs keyed by permanent species code and a demonstration mark.
Earlier revisions stay readable without a new key. Result entry uses the copied subject and the
ordered revision. `results_result` and each revision keep the original dilution with its qualifier,
an exact PostgreSQL `numeric` reciprocal, the species code, the interpretation and its demonstration
mark. Missing rules and ambiguous qualified values have distinct outcomes. Catalog 0009 checks
the settings and their frozen copy. Results 0005 checks the saved value and interpretation against
the order and extends the revision equality check. The existing reviewed-order lock still applies.
Each migration refuses reversal while its corresponding titre records or history exist.

For a supplied culture finding the ordered revision fixes two distinct choice lists. The
result and each numbered revision copy the selected codes, wording and list value revisions
beside the existing reference numbers. The accession lock protects their direct parent and
kind. The result transaction checks the submitted references and list revisions together.
PostgreSQL rejects unrelated references, duplicate numbers, inconsistent copies and a change
of kind while a current result cites the record. A changed list label never relabels a saved
selection. The result history retains the correction reason. Audit events omit the supplied
findings and their correction text.

Reviewed references print in the result note. The frozen copy records whether any
identification is pending, independent of the laboratory's labels. The public JSON and CSV
share the printed note. Reports 0006 checks the kind against the reviewed rows and counts
a change of references or supplied codes as a correction in an existing amendment.

An optional `calculation` on a numeric component specifies two numeric component IDs from the
same test, an operation and a rounding rule. Catalog 0010 checks the graph and the frozen copy.
Under the order lock, result entry finds affected components in dependency order before taking
the component and unit locks. Missing inputs leave a line pending. Each available calculation
rounds once to the ordered precision and goes through the same interval comparison as an entered
number. Each output revision keeps a versioned formula and copies of its two inputs, linked by
result ID and revision number. `results.calculations.replay` uses that copy alone.

Results 0006 checks the copy against both input revisions on the same order, verifies rounding
with an exact quotient and remainder, and checks at commit that every available calculation uses
the latest inputs. A changed input creates a new output revision even for an identical displayed
number. Neither migration reverses while its respective calculations or history exist.

`results.selectors` gives the next items an order's lines in print order with their results
(`order_results`), an accession's (`accession_results`), the order's history (`order_history`) and
who entered or changed any value (`value_authors`). Triggers in
`results/migrations/0002_result_database_rules.py` keep a result's order, component, kind and first
entry, refuse deletion, keep revisions append-only and numbered without a gap, require each
revision to record its result as it is when written (so the first revision is the first entry's
even when later changes commit with it) and a result to change again only once that revision is
kept, check at commit (deferred) that a result's latest revision is kept, check that a number
equals the number its text writes and that a copied unit symbol or choice label is the record's
when written (read FOR SHARE), check that a line belongs to the order's test revision with its
kind, unit and list, and refuse a stricter isolation. The tables name, from migration 0001, the
reference interval a number was judged against (`interval`, PROTECT, with a CHECK that it and its
copy go together), and 0002 holds the copy true when written: revision, limits as written,
demonstration mark, the unit's symbol, the interval's component the line's, "judged" only in the
interval's unit. The units (the number's and the interval's, ascending id) and then the choice
value are read FOR SHARE whatever path writes; the interval row is read, not locked (what the copy
holds never changes; its revision changes under the component's lock, which the service holds FOR
SHARE). Reversing migration 0001 or 0002 is refused while any record of the results app or its
history exists.

#### Narrative results and sign-out

A narrative line keeps the section text, ordered diagnoses and report choice with each result
revision. Its ordinary text value contains only the diagnoses. Only the sections selected for
printing enter a report. The PDF, JSON and CSV use that saved projection. A private correction
still changes the revision and needs independent approval. An inserted snippet is a copy.
Its owner keeps a separate history of edits and retirement.

On an order with any narrative component, sign-out is the acceptance. The pathologist must
hold the review capability and be independent of all value and image authors. Each approval checks the
password once through the rate-limited account adapter. The review transaction holds the
account's password and name stable and checks the age and binding of the proof. A keyed digest
binds the page to the actor, order, subject, specimen, comment and exact result revisions.
A changed private section also invalidates that reading. The Approved sign-off and review
share a signer and timestamp. Database rules require the link and matching inputs. Review,
order status and audit commit with the sign-off. History retains the signer's recorded name
even after the account changes. The audit records the link without copying signed text.

#### Order files and printed images

Order files use the staff-only attachment owner. Changes take the result entry locks and
then lock the order's attachments in key order. Every upload, caption or selection change
and withdrawal advances the order revision and adds a file history entry. Original bytes
and their checksum remain in the attachment store. A still image also has an immutable,
bounded JPEG made from its oriented pixels on white. It carries no source file metadata.

Each accepting review with pictures pins the selected file revisions, captions and
checksums of both originals and JPEGs. The same selection forms part of narrative sign-out.
The report stores only those approved JPEGs with their captions, dimensions and checksums.
The PDF and staff report page use that frozen copy. The [JSON projection](report-data-v5.md)
exposes only captions. A later withdrawal leaves released copies intact. During an amendment,
only a difference in printed captions, picture bytes or their order counts as an image correction.

#### Necropsy case records

A case pins the first text result revision of one received `BODY` order. The result keeps
its ordinary history and requires pathologist sign-out. The private dated disposition and
the report summary have separate append-only histories. A change to a released summary
requires a supervisor's amendment naming the last disclosed summary for that order.

Under the accession lock, summary approval binds the exact summary and accepting reviews
of the gross findings and other-section orders on existing descendant records for that
subject. Section identity follows the ordered catalog revisions. An author of any covered
result, image or summary revision cannot sign. New or changed section work invalidates
the signature for future releases. Release checks the current signature again and freezes
its identity on the reported order. [Case JSON](report-data-v7.md) omits internal identifiers,
drafts and disposition. Earlier releases keep their original schemas and bytes.

#### Pathology assignments and queues

Each assignment keeps the order, pathologist, acting account and time in append-only history.
A supervisor may assign, reassign or clear the current assignment. A pathologist may take an
unassigned open case. Changes to a saved assignment require a reason. The service holds the
acting account and prospective assignee before the accession and order, then rechecks eligibility,
current sign-out and the assignment shown on the form. The assignment gives no review authority.

The dashboard and Pathology cases list use one query for each queue. Outstanding other-section
orders use the section recorded on each ordered test revision. An optional laboratory deadline
uses elapsed hours from the first gross finding revision, with any released report on the
accession clearing the alert. The deadline's changes also have an attributed history.

#### Personal staff authorization

The acting account holds its access gate through entry, correction, comment, completion or
review. The service checks the applicable personal grant after locking the order and records
its identifier in the same audit event. Adding, changing or withdrawing an order's image or
file and recording a necropsy case's summary need the entry grant the same way, and signing
that summary needs the review grant. Official orders also require the person's certification
for that test. Eligibility uses the test and section on the order's saved revision, with the
transaction's start date in the laboratory's time zone. Either boundary day counts. A withdrawal
takes the recipient's gate exclusively, so a waiting writer sees the withdrawal and an existing
writer finishes first. A supervisor changes a grant by recording a withdrawal and a new grant.
These records and changes to the notice period are append-only.

For the first upgrade, stop older writers and apply the additive migration with
`python manage.py migrate`. Restrict the new application to managers while they record the
laboratory's grants and certifications in **Staff authorizations**. No existing account receives
access from this migration. Run `python manage.py check_authorizations` before reopening entry
and review. It reads active tests and outstanding orders, checking current entry and independent
review coverage, including value and image authors and official certifications. For a test with
a narrative line and an order with a necropsy case it counts only members of the Pathologist
role as reviewers, because only they sign those out. Complete orders need only
review coverage. Resolve gaps against the laboratory's records and rerun the check. It grants
nothing. Keep every writer on this release or later. Once records exist, fix forward.

#### Independent review

`results.reviews.review_order` accepts a complete order, which makes it reviewed, or returns it to
the entrant with a reason, which puts it back in progress; each takes the order's next revision,
writes a `Review` (decision, reason, the order's revision decided on, who and when) and an audit
event on the order (`orderedtest.reviewed`, `orderedtest.returned`), and makes the accession's
status follow its orders. The reviewer has a staff role and the capability Can review and release
results (`results.permissions.require_reviewer`; `accounts.roles.CAPABILITIES`, permission
`accounts.review_results`), decided on the acting account as the change holds it, and is never an
author of any revision of the order's results or images (`value_authors`), read under the order's lock. The
service takes the results lock order (account, accession FOR UPDATE, specimen FOR SHARE, order FOR
UPDATE, then the comment FOR SHARE); the results are read, not locked, because every writer of
one holds the order. The review page carries the order's revision and a claim of the accession's,
the specimen's, its received specimen's (whose collection day it shows; a derived specimen has
none of its own) and the comment's revisions it showed, compared under those locks; a page drawn
again after a refusal says what changed from its own reading only (`review_views.from_reading`).
Its form keeps the revision and the claim with what is typed when a session ends by a limit
(`kept_revision`, `kept_claim`). While an order is reviewed, a correction of the accession or of a
specimen is refused exactly when it would change an input of the order's judgement (the collection
day its specimen takes, the animal's copied species, sex and breed, and its age on that day), worked
out by result entry's own `results.intervals.order_judgement_inputs` (registered with
`accessions.orders.register_judgement_inputs`) before and after the change under the accession's
lock, which a review holds too.

`results.review_selectors` gives the review queue (`review_queue`, complete orders with the time
of their latest completion and whether the reader entered a value), the returned orders
(`returned_orders`), the dashboard figures from one aggregate query each (`review_figures`,
`returned_figures`) with the addresses of the lists that show exactly their rows, and the review
state a report reads (`review_state`, `accession_review_states`, `reviewed_by`). Triggers in
`results/migrations/0004_review_database_rules.py` keep reviews and completions append-only and
numbered without a gap, refuse a review of an order that is not complete, at another revision, or
by an author of a value (holding the order FOR NO KEY UPDATE first, so a value saved meanwhile is
seen), check at commit (deferred) that an order is reviewed exactly when its latest review accepts
it and that the review moved it to a later revision, refuse an order becoming reviewed except
through such a review, and lock a reviewed order: neither its row nor its results, their revisions
or its comment change (each write reads the order FOR SHARE). Reversing 0003 or 0004 is refused
while a review, a completion or their history exists.

## Reportable conditions and notification records

One laboratory keeps one list. Only supervisors and administrators can read or change its
conditions, matches and notification records. This scope spans the laboratory, including sections
a supervisor does not lead. No review capability follows from that role. A reviewer's existing
capability authorizes the acceptance and its automatic matches without giving the reviewer access
to the list or its contact details.

A local code identifies a condition and a test component across revisions. Each publication
stores its list version, authority, category, cited source, elapsed target, frozen test revision
and complete set of equality alternatives. Each published revision keeps the unit symbol shown
under lock, even if the symbol changes independently of the test. The target is measured in
elapsed minutes from software review, independently of the working calendar. No list, authority or
deadline is installed. The demonstration creates examples only around its own synthetic review
in a sealed demonstration database. Only there can a specimen marked as a demonstration
create matches, including on a later manual review.

At READ COMMITTED, publication holds the acting account and catalog rows in catalog order, then
takes a transaction advisory lock exclusively. `results.reviews` lets installed apps hold their
policy after the order and comment locks, before dating an acceptance. The conditions app takes
the same lock shared and, once the order is reviewed, reads the committed policy. Both writers
read PostgreSQL’s clock after taking their locks. Concurrent acceptances can proceed together.
A publication either precedes the review or waits for its transaction. A failure to record or
audit a match rolls the whole review back.

A match identifies the published alternative, accepted review and exact result revision.
PostgreSQL uses the same equality query to select and check matches. It compares the test and
component IDs, kind, numeric unit ID and exact number with its qualifier, choice ID or complete
case-sensitive text. Lines without a value cannot match. A later acceptance of an unchanged
revision keeps the first match for that code and its original clock. Another result revision
gets its own matches. While a result no longer has that reviewed revision, its earlier matches
stay readable outside the active queue. Policy changes never rewrite or close an earlier match.

The notification service holds the actor, accession, order and match before checking the
latest entry. Cancellation removes matches from the active queues and keeps their history
read-only. Migration `conditions.0002` checks the accession under lock before either insert.
A correction retains the previous entry and a reason. Withdrawal removes the current record from
the count of recorded notifications, preserving the history. PostgreSQL enforces a single
successor, immutable rows, complete publications and the links between these facts. Audit payloads
carry record identifiers only. Opening a match records access to it and any notification history
shown. The correction form also records access to the notification it displays. These notes omit
contact details. No notification goes to the outbox or a released report. Apply migrations and
update all review writers before publishing the first condition. Migration `conditions.0002`
leaves prior records unchanged. Both migrations refuse reversal while any of these records,
audit events or access records exist, so neither cancellation guard is dropped.

## Reports

A report version (`reports.models.ReportVersion`) is one release of an accession's report by a
holder of Can review and release results, numbered `<accession number>-R<n>` from 1 without a gap.
It keeps the frozen copy of what it reports as canonical JSON (`content`, built by
`reports.content.read_accession`: the laboratory's name and address, the accession, submitter and
owner, the collection premises as `accessions.selectors.collection_premises` gives them, the
animals as the accession copied them, the specimens as
`accessions.specimen_selectors.specimens_with_lineage` lists them with their decisions (a derived
specimen under its parent, with what it is, what it was made from, the day it was made and its
received specimen's deviation statement), and each order reviewed (its lines, comment and
reviewer), pending or cancelled, with the panel it was ordered from as the order shows it; values
of an order not reviewed are never copied), the release's details (`release`: number, kind, time, releaser's name and the versions it
replaces with their kinds), the PDF drawn from both (`reports.pdf`, nothing fetched from outside;
the report number and page number on every page and an end of report) and the SHA-256 of the copy
and of the PDF. `ReportedOrder` records how the version reports each of the accession's orders
(reviewed with its accepting review, pending, cancelled), which is what Reviewed, not yet released
(`reports.selectors.unreleased_figures`, equal to the Accessions list at `?report=unreleased`)
counts against. A later acceptance of the same order counts until a version names that
review. `reports.report_data` generates a [JSON copy and results CSV](report-data-v1.md)
from the frozen release and content. [Amended JSON](report-data-v2.md) also names the
earlier report, reason and changed items as printed. The data download reads those two
fields after checking the same scope as the PDF. Each download uses
`attachments.downloads.file_response` and creates a `core.access` record of kind File on the
version before serving the bytes. A HEAD request or an authorization refusal creates no such
record.

`reports.dashboard` declares Reviewed, not yet released (`core.dashboards`): capability Can review
and release results and no roles, so it is on every dashboard of a holder, as Waiting for your
review is; counted over the Accessions list's rows (`accessions.views.ACCESSION_LIST`) at
`?report=unreleased`, its oldest the earliest unreported accepting review
(`oldest_unreleased_review`). It narrows the accessions app's Deviations without client
consultation to accessions with no final version by a registered refinement, not the frame: the
reports app registers the Specimens list's filter Final report
(`accessions.specimen_list.register_list_filter`, applied in that list's refine, as
`accessions.forms.register_list_filter` is on the Accessions list) and adds `final_report=no` to
the figure's filters through `accessions.dashboard.narrow_deviations`, so the figure's link,
count and definition carry it and the accessions app imports nothing of reports. Everything a later
app registers with accessions (those filters, that narrowing, the reported status rule and the
results app's judgement readers) goes through `accessions.registry.Registry`, which keeps each
registration per key and app (another app's never displaces an installed one's; keys and readers
are compared, not hashed) and uses those of the apps installed: an app switched off in the
settings, at start, adds nothing. Several narrowings of one figure by one app all apply.

`reports.services.release_report` holds the acting account, refuses an isolation stricter than
READ COMMITTED, locks the accession FOR UPDATE (every writer of its specimens, orders, results,
reviews and its cancellation takes that row first), reads the copy under that lock, decides the
kind from it (final when every specimen is decided, every order reviewed or cancelled and no
identification or case summary pending) and compares it with the page's signed claim (the copy's SHA-256 and the number of versions). It
refuses a cancelled accession, one without a specimen, a preliminary version with nothing reviewed
and a copy equal to the latest version's. A version may follow a final one for an amendment or a later order. In the same transaction the accession's status follows through its one status rule,
`accessions.orders.follow_orders`, which asks the rule the reports app registers
(`reports.selectors.reported_status`, Preliminary, Final or Amended, used only while reports is installed,
decided when it would be asked, as the judgement readers are) once a version exists; an accession with
a released version is not cancelled. Triggers in `reports/migrations/0002_report_rules.py` keep versions, reported
orders append-only, number versions without a gap, check the code, the checksums,
the PDF header, the release details and the versions replaced, that the kind agrees with the
accession's specimens and orders (read under the accession's row FOR SHARE), and that each version
reports every order once (deferred to commit); they refuse a stricter isolation. Reversing either
migration is refused while a version, its rows or its history exist.

A new add-on after a final version, including a complete amendment, requires the next release
to be final. The existing replacement list names that version. Every active add-on must appear
as reviewed in the latest release before an amendment can open. Listing it as pending on a
preliminary report leaves its results outstanding. Identical timestamps cannot hide new work.
The reports app registers its order-form reading through `accessions.add_ons.REPORT_READERS`.
Migration 0005 also prevents overlapping an unreported add-on with an open amendment.

### Earlier results for an animal

The animal record lists accessions linked through an individual subject. Entry and review
show up to three earlier results per ordered component in the page's snapshot. These reads
leave history access records. Only a current version that names the effective accepting
review can supply a value. The selector excludes outside work, undone lines and accessions
under amendment. It checks animal, submitter and site identity, the ordered component and
compatible kind, unit and choice list. The received specimen's collection day must precede
the target's. Report numbers, dates and values come from the frozen source copy.

Printing is opt-in per version. The signed preview names the source accessions. The digest
covers the selected values, source versions, content checksums and reviews. After holding
the actor and recipient parties, release locks all named accessions and the target together
by ascending id, then recomputes the selection. A changed preview or any additional recipient
prevents release with earlier results. The audit event records the source version ids.
The new copy keeps only the selected fields from each original line. It never follows
earlier references in a source report or changes an existing version.

### Amended reports

A supervisor opens an amendment on the latest released version. The signed form and the
transaction agree on that version, accession, animals, specimen and order revisions, and the
accepting reviews and result revisions that may be selected. The service holds the acting
account and referenced parties, then the accession, its subjects, specimens, orders and results.
The reason, selected lines and private detail changes are immutable. Audit entries identify
records and changed fields without copying names or values.

A selected input also reopens every calculation that uses it, including indirect dependencies.
New calculations keep the exact revised inputs even when rounding leaves the same answer.
Other lines and the comment stay locked. A change in judgement inputs also needs the
affected results on descendant specimens. A corrected species also affects titre
interpretations. Those results get a fresh judgement and revision under the supervisor's account. All authors of values remain excluded from review.
PostgreSQL checks the original acceptance and selection, the scope of detail and result
writes and the new acceptance at release. The unique successor names its amendment.
The release preview binds the reason, changes and new review and result revisions.
Completeness remains preliminary or final. An amendment to a complete report with no pending
work gives the accession status Amended.

### Report recipients and manual delivery

Client services, supervisors and administrators can name an additional organization and
optional site and contact, replace or revoke a recipient with a reason and record mail
or fax sent outside the application. The service holds the actor, parties and accession
in that order. The release preview binds the recipient list separately from report content.
Under the same locks, the release rechecks eligibility and creates one immutable delivery
per recipient before recording notices. Each dispatch identifies its delivery, sender,
sending time and recording time. The dashboard counts each version with outstanding mail or
fax once and uses the same filter as Report deliveries.

Migration `reports.0006_report_recipients` leaves earlier versions without deliveries.
Earlier notice routes remain submitter routes. Recipient and delivery history prevents
rolling back the delivery tables.

### Local report exports

After recording the reported orders, the release calls `reports.services.RELEASED` handlers
inside its transaction. The export handler holds the target list against configuration
changes, then locks the code map keys in the same order as a map import. It freezes the
[report JSON](report-data-v1.md) and, separately, the test and component mappings for the
laboratory's release day. An absent map stays null. Display names and unit symbols cannot
supply codes. A release that rolls back leaves no file or dispatch. The demonstration seed,
a deployment with its demonstration marker, and an accession with a demonstration specimen
are excluded.

The scheduled job locks each due dispatch separately, rechecks the source, target revision
and checksums and records the local receipt with its audit event. It uses the email job's
retry intervals and attempt limit. A busy source is deferred one minute without counting a
failure. A disabled or revised target stops outstanding handoffs for its previous revision.
Administration requires the active Administrator role. A resend links to the previous dispatch
and reuses its files. Confirmation binds to the latest report version as well, so release of
another version while the form is open requires a fresh decision. Only a completed handoff
offers downloads. A file read records access on its receipt.

PostgreSQL protects the target revisions, files and receipts from changes and deletion and
permits only a waiting dispatch to advance. Include the database in backups. The migration
refuses reversal while exports, targets or their history exist.

### Reports in the client portal

`reports.portal.portal_scope` reads the account's current access once. A whole-organization
grant covers its organization's submissions. A site grant covers submissions from those
active sites. An additional portal recipient may read only versions with a delivery under a
current grant. A site-limited account needs the named recipient site. A named contact also
requires a matching account link. Each named party must still be active. Revocation ends
access through that recipient immediately. Re-adding the same recipient covers future
versions only.

The list, submission, search, counts and PDF, JSON and results CSV downloads use the same
authorized versions in one reading per request. Each successful download records File access on the
version. HEAD requests and refusals leave no File access record. After the first release, the
reference, subject labels and dates come from the latest version the account may read.
The submitter can follow current work. Additional recipients see only the state of their
latest shared copy. Unreleased corrections stay private even when a reader filters the list.

`reports.portal.home_figures` uses two aggregate queries over the list's filters. New reports
counts latest authorized versions released on one of the last 30 laboratory days with no
File access by this account. At the laboratory excludes Cancelled, Final and Amended, and
gives the preliminary count and oldest receipt.

### Submission requests

A declaration is independent of the animal register. Portal users cannot search for a match.
`submissions.selectors` intersects the current organization with authorship, whole-organization
access or access to the active site. The same scope covers history, waiting counts and original
PDFs. A link to the resulting accession also requires `reports.portal.portal_accessions`.

`submissions.services` holds the acting account at READ COMMITTED and, under that hold,
requires its portal grant in force (`require_sender`): an ended, reset or missing grant refuses a
new request, and a site-limited grant must name one of its active sites. It serializes retries by
submission token. The submitted copy includes the sender and the catalog labels, versions and
panel members. Its QR contains the public request number alone. For receipt, the service locks
the request, checks the receiver and holds the selected identities and catalog records. Stable
row keys associate the specimens with existing animals by ID and new ones by their position
among the new animals. The ordinary receipt services, the one-to-one receipt with any differences
and their reason, and the audit events commit together. PostgreSQL protects both copies against
changes and removal. A cancelled accession keeps its receipt.

## Result holds

The holds app registers one provider with independent review. The default review queue and
its dashboard count exclude held orders. Both review decisions and every release check the
orders whose results they would use. A release checks all reviewed orders in the proposed
copy, including repeated results and amendments. Pending and cancelled orders carry no values.

After the actor and before any accession or recipient, review and release take a shared
transaction advisory lock. Placing and lifting take it exclusively, including when no hold
exists yet. PostgreSQL checks the period against its clock after waiting, in the laboratory
time zone recorded at placement. The database protects each hold, its fixed order selection
and the separate lift against changes and checks reviews and reported orders on insertion.
The service writes the audit event in the same transaction. Reasons and external references
stay in the supervisor records.

The affected reports list uses the test identity on orders recorded as reviewed on each
version, the local release day and the frozen submitter and delivery records. A later
revocation does not remove an earlier instruction. Manual dispatch is separate evidence.

## Referrals

A referral's current state is its latest numbered record on the order. Each receipt owns
one inspected, staff-only attachment. Withdrawal keeps the bytes and the original record.
Only the referral service can add or withdraw this evidence. It holds the acting account,
accession, specimen and order in the same order as result entry, then the referral and file.
A new record or withdrawal advances the order revision, invalidating outstanding entry and
review forms. Register changes leave recorded names alone. Both dashboard counts use the
send-out list's filters and the current register's optional calendar-day deadline.

PostgreSQL ties the current source to each result revision and review. A new source requires
the entrant to recheck every saved line. The release freezes the name from the accepted
review. An amendment can correct the attribution alone. Earlier source records, reviews
and PDF versions stay intact. The guarded migration refuses reversal once a laboratory
or referral has been recorded.

## Price lists and accession charges

The first publication fixes one currency. Each numbered publication replaces the whole
list from its effective laboratory day. For the same day, the highest number wins.
Publishing holds a conflicting lock on the price list table while order placement takes
a shared lock before reading the clock. This works even before the first publication.
PostgreSQL checks raw numeric values before rounding could hide a third decimal place.

The billing app registers callbacks with the order, accession and report services. They
write under the clinical action’s existing accession lock, in its transaction. An order
without a price still records a line. A panel line links every original member. A price
decision, payer correction, reversal or readiness decision adds a record. Billing
and Administrator can read the amounts on staff pages. Other roles authorize their own clinical actions
without receiving prices in the response, report, notification or clinical audit entry.

`billing.selectors.ready_charges(actor)` returns eligible lines once each, including
their charge IDs, current `bill_to_id`, `signed_amount`, `currency_code` and `ready_at`.
Credits are negative. A priced line becomes ready once, on the first qualifying final.
Assigning a price later uses the latest final that covers the order, with readiness
dated at assignment. Later amendments and add-ons preserve existing readiness.
New orders require their own coverage in a final.

Apply migrations before enabling new writers. Drain earlier order writers during the
changeover because only the new application records charges. Existing orders keep their
history and acquire no retrospective prices. A missing billing table is an installation
error and rolls back the action. The migration refuses reversal once financial records
or their history exist.

### Issued invoices and credit notes

An invoice covers all unissued charges for one payer whose readiness falls on the selected
laboratory days. Preview reserves nothing. Issue compares the signed selection after holding
the actor, laboratory, payer and matching accessions. The database serializes issue with
readiness, payer changes and reversals for that payer, including work on other accessions.
Each document series takes its next number in the issuing transaction. A credit holds the
original invoice while checking cumulative line amounts and the net invoice total.

The database keeps the parties, dates, issuing name, original charge links, signed amounts
and exact PDF with its SHA-256. The download reads those bytes and records file access.
A credit note copies the original parties even after a rename. A later payer change leaves
issued work alone. An older writer trying to move issued work fails the transaction.

In the portal, the payer on the issued copy determines ownership even when a different
organization submitted the work or later takes over billing. The portal checks the active
account, organization, whole-organization grant and linked active Billing contact in the
same reading as the documents. A site grant cannot open a PDF covering multiple sites.
The home count and list use the same per-account File access history. Only a served PDF
counts, with no age limit. The portal sends the stored bytes through the same private file
response and access recording as the staff download.

Apply billing migration 0002 before enabling issue. It creates no retrospective documents.
Drain old billing writers before first issue. A code rollback leaves the migration in place.
Older billing screens can show invoiced work as ready. Restore the current version before
resuming billing. Reversal is refused while issued documents or their history exist.

The accounting CSV selects by the stored laboratory issue date. The export reads the current
staff role and the frozen document lines in one PostgreSQL snapshot. It reads neither the PDFs
nor current payer details. The private attachment carries one access record per included document
and one period audit event with the dates and document and line counts, including for an empty
export. The response is sent once its history is recorded. [CSV format](accounting-csv.md)

### Billing dashboard

The dashboard reads the same filtered queries as its Charges, Accessions, Client
organizations and Invoices links in one snapshot. The Billing role gates the financial
figures and both financial filters on shared staff lists. Ready lines use the effective
payer and its current contact responsibilities. The issue figures use each document's
stored issue date and signed total.

## Turnaround

Each order uses the code in its frozen test revision to find the laboratory's numeric target.
The catalog's free-text target remains the wording for submitters. A missing numeric target
leaves the order unscheduled. The initial working week is Monday through Friday, with no
holidays. The receipt day and month boundaries use the configured laboratory time zone.
Targets count working days after receipt. Zero means the first working day on or after receipt.

Open queues and monthly counts both calculate the deadline using the rules in effect when
read. This lets a supervisor correct a holiday and see its effect immediately, including on
earlier months. The month is the accession's receipt month. A completion on or before the due
day counts as on time. The first transition into Complete or Reviewed records the instant in
the order's transaction. Orders already finished at installation have an unknown completion
time. A review after completion preserves the original instant.

## Specimen retention

A review binds each noncancelled order on a specimen to its reviewed row in the current final
report and to a numbered local class. PostgreSQL protects all entries against updates and
deletion. It checks that the review covers every applicable report row and uses the longest
period. A later report, corrected accession or specimen, or replacement class takes an open
schedule out of the due list until a supervisor reviews it again. The history keeps the local
release day, time zone, class versions, explicit choices and first due day.

Changes hold the acting account, then the accession, specimen and catalog tests in test ID
order. Writing a class takes the account and the test. Every entry and its audit commit
together. Migration `retention.0001_records` adds empty tables and refuses to drop them with
history present. Migration `retention.0002_cancelled_records` checks the accession status after
locking the accession and specimen. Cancellation closes the record to new location entries
and corrections, including a write that waited for cancellation to commit. Reversing 0002
restores the earlier check without rewriting history.

## Monthly laboratory indicators

A supervisor or administrator can read the whole laboratory. Each page uses one database
snapshot. The overview reads only the latest totals and labels for each closed month. It
groups the current month and any months awaiting closure in the database. Each chart uses the
same values as its table. A link to a closed count names its revision. The records and count
history are paginated in the database.

A close or recount holds the acting account and a transaction advisory lock for the month.
A recount must name the latest revision and give a reason. One query captures identifiers,
labels, dates and outcomes from the same sources as the live figures, including the due day
calculated by Turnaround. A turnaround outcome also depends on the laboratory day of counting:
the day of the close or recount (its saved time and zone), or today for a live page. An order
with a known first completion is on time or late whatever its status now. An order never
completed is past due, and counted late, once its due day is before that day. Otherwise it is
saved as not yet due, outside the share. No copy of results or client details is needed. The
totals come from those records. Both commit with the attributed audit event. Database triggers
require the event and prevent later additions, edits and deletions. The migration refuses
reversal while counts or their history exist.

## Stored records and files

Audit events record who acted, when and why. Database triggers protect history: audit events,
access records, sign-offs, sign-in history, deactivation records, laboratory logos, and the bytes
and metadata of attachments (a file's one withdrawal excepted). A withdrawal or correction
preserves prior material. Database administrators with control of the tables and triggers remain
within the deployment's trust boundary. [Backup and restore](operations.md)

Logos and attachments live in PostgreSQL with their hashes and metadata, so a database backup
includes the files. Lists read metadata separately from file contents (`AttachmentBlob` holds the
bytes in a table of its own). Attachment intake checks size, count, file extension and type-specific
properties of the bytes (`attachments.inspection`: images are opened by Pillow in their format only,
a PDF must start with its header, Word and Excel files must be packages without macros, text must
not be markup); the browser's type and the file name are never trusted. The limits are settings
with defaults (`attachments/limits.py`). That inspection is a format check, not a malware scan.

A feature registers each kind of record that carries files in `attachments/owners.py` with a
`readable` selector (the same one the record's pages use, so a file is out of reach exactly when
its record is), an `attachable` check and the record's page. `attachments.services.attach` stores
the files in the transaction of the change they come with and records an audit event holding the
file's id, owner, size, type and checksum, never its name or content. A supervisor withdraws a file
with a reason (`attachments.views.withdraw`, which a feature mounts under its own routes); a
withdrawn file never reaches a portal account, and among staff only a supervisor downloads it. Every
download is answered by `attachments.downloads.file_response`: the stored bytes as an attachment
under a generated name, with the type decided at upload, `nosniff`, a sandboxing content security
policy, `Cache-Control: private, no-store` and `Cross-Origin-Resource-Policy: same-origin`, so a
browser never renders a file in the application's origin, and each download writes an access record
before the file is sent. [Attachment inspection](../attachments/inspection.py), [file
access](../attachments/services.py) and [the download answer](../attachments/downloads.py)

## User experience

Django forms and template components provide the same labels, error feedback and keyboard behavior
across pages. List filtering, sorting and pagination run on the authorized queryset
(`core/lists.py`, `core/grids.py`). DataTables manages column presentation. Table layout and other
presentation preferences belong to individual accounts: stored in the database
([core/preferences.py](../core/preferences.py)), read once for each request and never copied into
the session, because two tabs of one sign-in can answer at the same moment and each saves its whole
session as it ends. A change made in the page (a column shown or hidden, the sidebar collapsed) is
posted at once (`static/js/preferences.js`, with `keepalive`); two changes of one setting made
within a moment of each other each write the setting as they are handled, and the one written last
is kept. Every save compares with what is stored, not with what the request read: a list's page
size and sort, and the What's new mark, are combined with the stored value holding its row, and a
list saves only the page size and sort it applied with valid filters, once the response is ready
(not a sort it does not offer, not with refused filters, nothing for a lookup or an error). A
person keeps at most 300 preferences; an addition counts and inserts holding that person's additions
lock, so two at the same moment cannot both take the last place, and the count needs READ COMMITTED,
Django's default. The first page's What's new mark is recorded as that page is drawn, for the account
it is drawn for, and keeps at most 400 entry ids. A save the preferences refuse leaves the page as
drawn without recording the visit. [UI standards](ui-standards.md)

Page help is versioned content selected by the authorized page's route and variant
(`core/page_docs.py`, [docs/pages](pages)); a test fails when a mounted page has none. Downloads and
POST actions are explained on the pages that invoke them. Staff What's new and the generated
changelog read the same entries from `changelog.d/`. [Release notes](../CHANGELOG.md)

## Deployment and recovery

The Docker image runs Gunicorn and serves static assets through WhiteNoise. PostgreSQL holds the
persistent data. Migrate once before serving a new release, and keep migrations compatible with any
older instances still serving traffic. Publish subsequent schema changes as new migrations. A code
rollback does not reverse a migration.

`/health/` checks the process and `/ready/` checks database readiness. The normal deployment and
the resettable demonstration have separate Blueprints (`render.yaml`, `render.demo.yaml`). Only the
demonstration enables the reset command. A reset checks the database's identity and schema, locks
application tables and reseeds in one transaction. Operators choose their host, mail delivery,
backups, retention, recovery objectives and access policy. [Deployment](../README.md) and
[operations](operations.md)

## Verification

Run server tests with PostgreSQL, collect static files before testing templates, and exercise staff
and portal journeys at desktop and phone widths. Use a separate database for restore checks. The
contributor guide lists the test commands. [Contributing](../CONTRIBUTING.md)

Run the full test suites locally or start them manually on GitHub. On pushes to `main`, GitHub
tests the packaged application, runs static analysis and scans for secrets. On pushes to `develop`
it scans for secrets and runs the deploy check (the packaged application's container test with
the demonstration reset), and the public demonstration deploys the commit once both pass.
Dependency and image scans run separately so a new advisory cannot block deployment of an
unrelated fix. The [security policy](../SECURITY.md#what-is-checked) lists the triggers for each check.
