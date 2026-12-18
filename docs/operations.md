# OpenBGA Veterinary LIMS operations

Use the [installation guide](../README.md) to set up the application. The procedures below
cover recovery, access controls and the optional public demonstration.

## What is protected

PostgreSQL holds the application state, including accounts and MFA credentials, client
records, attachment bytes, laboratory logos and audit events. Back up the entire database. The
container filesystem is disposable.

Keep the database backup encrypted and restrict access. It contains the authentication
secrets and recovery codes stored by django-allauth. Back up the deployment configuration
and secret keys separately in a secret manager. Reusing the deployment's secret key on
recovery preserves signed sessions, tokens and the seal used by a demonstration database.

The database enforces restrictions on updating and deleting history. A database owner or
superuser can change the schema or disable triggers. Restrict database administration and
keep separately protected backups.

## Decisions the operator must make

Set recovery time and recovery point objectives, backup retention, an encrypted off-provider
destination and a restore-test schedule. Check that the provider's plan meets those
objectives. Give each person a separate account so that audit events identify the people
involved. Write the laboratory's record retention statement (Setup > Record retention): the
application never deletes records by itself, and the statement schedules nothing.

## Introduce the method register

Plan for an interruption to new orders when upgrading. New and existing installations
require a method approved by the laboratory for every test in a new order, including each
panel member. The migration creates no approvals and leaves existing orders and revisions
unchanged. Older orders can still be completed.

1. Before upgrading, list the active tests and panel members. Arrange for a supervisor to
   record the methods and for a different supervisor or pathologist to review them. Gather
   the laboratory's document references and evidence.
2. Back up the database. Stop web and background processes so older code cannot accept
   orders during deployment. Apply all migrations with `python manage.py migrate` and start
   the new release. Remove `ORDER_TESTS_WITHOUT_METHOD` if present. It has no effect.
   **Setup** > **Security settings** confirms that ordering without approval is refused.
3. Follow [Test methods](workflows.md#test-methods). Check each test under **Reference data**
   > **Tests** before resuming orders. A draft or retired method alone cannot be used.
   If a test lacks approval, the application refuses the entire selection.

The reverse migrations for catalog 0021 and 0022 require an empty register and no associated
evidence, corrections, files or audit history. The check takes exclusive locks at READ
COMMITTED. Run it with the application stopped only after checking the migration plan.
Once the register has history, preserve those records and plan a forward correction.
An existing demonstration gains the new examples on the next deliberate demonstration reset.
Never reset a working laboratory to populate methods.

## Take a backup

Use PostgreSQL 17 client tools. Configure connection details using PostgreSQL service
definitions and a protected password file. The examples use service names `veterinary_lims_source`
and `veterinary_lims_restore`. Give the second service its own empty database on an isolated
instance. Confirm the database and host before running a restore.

```sh
pg_dump --dbname=service=veterinary_lims_source --format=directory --jobs=4 --no-owner --file=veterinary-lims.dump
```

Encrypt and copy the backup to its destination. Record the time, application revision and
database version. To compare source and restored counts, suspend writes while taking the
dump and recording the source counts. Queries issued separately from the dump can otherwise
see a different snapshot.

## Restore into an isolated database

```sh
pg_restore --exit-on-error --no-owner --no-privileges --jobs=4 \
  --dbname=service=veterinary_lims_restore veterinary-lims.dump
```

Use a role with permission to create the objects in the empty database. Grant the application
role its usual privileges before testing. A provider's point-in-time recovery can also
supply an isolated restored database.

## Verify the restore

1. Start the same application revision with its database connection pointed at the restore.
   Keep outbound mail disabled. Run `python manage.py migrate --check`.
2. Compare these counts with the source summary taken while writes were suspended. An
   installation that captures additional business records can include their tables too.

   ```sql
   select 'accounts', count(*) from accounts_user
   union all select 'organizations', count(*) from clients_client
   union all select 'sites', count(*) from clients_clientsite
   union all select 'contacts', count(*) from clients_clientcontact
   union all select 'attachments', count(*) from attachments_attachment
   union all select 'audit events', count(*) from core_auditevent
   union all select 'access records', count(*) from core_accessrecord
   union all select 'sign-in history', count(*) from accounts_signinevent;
   ```
3. Check stored files and logos. Both queries should return zero.

   ```sql
   select count(*) from attachments_attachment a
   left join attachments_attachmentblob b on b.attachment_id = a.id
   where b.data is null or octet_length(b.data) <> a.size
      or encode(sha256(b.data), 'hex') <> a.sha256;
   select count(*) from core_lablogo where encode(sha256(image), 'hex') <> sha256;
   ```
4. Compare non-internal triggers against the original database and verify the restore
   serves `/ready/`. Sign in and open a known client organization. Record the result of the
   drill.

## Enable critical limits after an upgrade

1. Run `python manage.py migrate` first. Confirm that `catalog.0011_critical_limits` and
   `results.0007_critical_results` are applied. Existing intervals start with no critical
   limits. Leave those fields empty during the rollout.
2. Replace every process that can write results, including web instances, workers and
   scheduled or manual commands. Let any in-flight work on the older release finish.
3. Only then let supervisors add intervals with critical limits. Each matching result must
   now save the limits it used, even when the number is inside the ordinary interval and
   carries no flag. PostgreSQL rejects an older writer that omits those limits.

After activation, keep the migrated database and use an application version that supports
critical limits and the call log for any rollback. Reversing these migrations is blocked
where it would discard limits, saved comparisons or call history.

## Recover production

For a bad application release, check whether the previous revision works with the current
schema before redeploying it. Restoring an older database discards newer writes.

For data loss, stop writes and retain the damaged database. Restore to a separate database,
verify it and reconcile records created since the backup with the laboratory. Switch the
application to the verified database. Keep the old copy for the laboratory's recovery and
retention requirements.

## Security settings

Setup > Security settings shows administrators the values this deployment runs with, among them
the session limits, the failed sign-in limit, `SECURE_HSTS_SECONDS`, `CONTENT_SECURITY_POLICY` and
whether email sign-in codes are available. The session limits and the second-factor rule are set
on that page; deployment settings are changed on the host, not on that page. The page compares
the configuration files as they were when the application started, so restart the application
after changing them, and do not replace them while it starts or runs. Bytecode compiled in
unchecked-hash mode is not compared with its source, so do not ship the configuration that way.
The [safeguards reference](safeguards.md) separates what the application does from what stays
with the laboratory and its host.

## Assistant access

Assistant access is off until an administrator turns it on in Setup > Assistant access
([assistant access](assistant-access.md)). Before then, and whenever `PUBLIC_URL` is not an HTTPS
origin with no path, its addresses (`/mcp`, `/oauth/authorize`, `/oauth/token` and the two
`/.well-known/` metadata addresses) answer 404. To offer it, set `PUBLIC_URL` to the laboratory's
public HTTPS origin, route those addresses from the root, and keep query strings, headers and
bodies on them out of proxy and platform logs. On a sealed public demonstration, list the client
IDs allowed in `ASSISTANT_DEMO_CLIENTS` (comma-separated; empty allows none). Fetching a client's
metadata document needs outbound HTTPS from the web service to the hosts the administrator lists.

## Marking a password as compromised

A superuser marks a password as compromised in the admin console. The mark ends the account's
sessions and the password no longer signs the account in on its own; the person must choose a new
password. After signing in through single sign-on, the person first gives
a code from the authenticator app or a recovery code. The marked password cannot confirm their
identity. If the account has no enrolled authenticator app, the superuser sets a new password on the
account's password page. Server processes of an earlier release neither enforce nor lift a mark: while a
deployment is still replacing processes, or after rolling back, mark passwords only once every
process runs the current release, check open marks after a rollback, and for an urgent case clear
Active on the account until the deployment has finished. Removing a password hasher from
`PASSWORD_HASHERS` that a mark's stored hash uses stops that password being refused as a new one;
Security settings then reports the setting as changed.

## Sign-in history

Each account's sign-ins, sign-outs and refused or failed attempts are kept in the table
`accounts_signinevent`. Database triggers write each session's sign-in and sign-out and refuse to
change or delete an entry. Refusals by the failed sign-in limit add at most one entry a minute for
each account, step and address, so a flood of refused attempts does not add a row each. A wrong
password or code that is checked adds one entry to the history of the account it is recorded for
(at sign-in, a wrong password whose name matches no account, or several, adds none; on
re-authentication it belongs to the signed-in person). At sign-in the failed sign-in limit bounds
the passwords and the second factor's codes checked, and each emailed sign-in allows a few wrong
codes in all, resends included; the account menu's Change password has a limit of its own (five a
minute for each account), and the admin console's own Change password has none. Entries are kept,
with no retention period and no setting to remove them; accounts are deactivated, not deleted, and
an account deleted by other means leaves its history in place, under its id. Do not delete
accounts: if one were deleted and the account id sequence then reset (Django's `loaddata` does),
a new account could be given the deleted one's id and would list its entries. The browser and
address recorded are those the request reported; the address follows
`ALLAUTH_TRUSTED_PROXY_COUNT` or `ALLAUTH_TRUSTED_CLIENT_IP_HEADER` (see below), so behind a proxy
without either, every entry shows the proxy's address. Each person reads their own entries of the
last 90 days, at most 100, on Sign-in history.

## Access records

The table `core_accessrecord` holds one row for each sensitive read that feature pages note
(`core.access`): the account, the capacity (laboratory staff or client portal), what kind of read
(a record opened, its change history, who opened it, or a file downloaded), the record's model
label and id, the request ID and the time, never what was shown. A trigger refuses to change or
delete a row. Records are kept with no retention period and no setting to remove them. Every file
download (`attachments:download`) writes one; this release has no page that lists the rows. If a
record cannot be written (the database refuses the insert), the page is not sent and the request
fails with a server error, logged by `veterinary_lims.request` with its request ID. Change events
(`core_auditevent.request_ref`) keep the same request ID.

This release sends no Django error report: `config/logging.py` replaces Django's handlers,
including the one that mails `ADMINS`, and with `DEBUG` off the error page shows nothing of the
request. A deployment that adds a mail handler or another reporter of Django's error report gets
the request's posted values, the names of uploaded files and the variables of the code that
failed, which can include personal data of staff and clients. A password asked for again and a
sign-in's credentials are hidden from such a report in this application's own code, but Django's
sign-in passes the password to its authentication backend as an argument its report filter does
not hide.

## Sign-in limits behind a proxy

Failed sign-ins, password resets and sign-in code requests are rate limited. By default the
address is the connecting peer. If a proxy serves everyone, requests can share one
per-address limit. Set `ALLAUTH_TRUSTED_PROXY_COUNT` to the number of trusted proxies
appending to `X-Forwarded-For`, or set `ALLAUTH_TRUSTED_CLIENT_IP_HEADER` to a header
your platform overwrites with the visitor's address. Verify the selected value from a known
client. Make sure visitors cannot supply that value themselves. The counters are kept in the
database table `veterinary_lims_cache`, which a migration creates, so every worker and instance shares
them. Their keys are HMACs made with `SECRET_KEY`: the table holds no name or address, and
rotating the key starts every count afresh. Every write or deletion removes the entries that have
expired, and none is removed to make room; an expired entry stays until the cache is next
written, which a sign-in attempt does and opening a page does not. A completed sign-in with a
second factor, and a password reset, clear the failures counted for their network address, and
the reset those counted for the account's email addresses. Replacing `CACHES` with a per-process
cache would give each worker its own counters again, and the Security settings page would say the
configuration changed. The same setting chooses the address recorded for each session at sign-in
and shown on Where you are signed in, and for each entry of the sign-in history; without it, every
session shows the proxy's address.

## Single sign-on

Staff can sign in through the laboratory's own OpenID Connect provider instead of typing their
password. It is off until `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are all set;
setting only some of them stops the application at start-up. Until then nothing offers it and its
addresses answer as not found. The public demonstration has no provider.

To turn it on, register the application at the provider as a confidential client that uses the
authorization code flow with PKCE (S256), with the redirect address
`<public address>/accounts/single-sign-on/callback/`, and set the settings below. The public
address is the one emailed links use: `PUBLIC_URL`, else Render's `RENDER_EXTERNAL_URL`, else the
first host in `ALLOWED_HOSTS` that is not a local one, over https. The redirect address is the same
whichever of the deployment's host names a browser used, so set `PUBLIC_URL` to the address people
use: a sign-in or a link started on another host name returns to the public address, where that
browser's session is not, and is refused as expired.

| Setting | Meaning |
| --- | --- |
| `OIDC_ISSUER` | The provider's issuer address, exactly as its discovery document states it: https, written in URL characters, no query or fragment. Plain http is accepted only on this machine's loopback address (`localhost`, `127.0.0.1`) and only with `DEBUG` on, for a developer's own provider; with `DEBUG` off it stops start-up |
| `OIDC_CLIENT_ID` | The client identifier the provider issued |
| `OIDC_CLIENT_SECRET` | The client secret. Keep it in the host's secret settings, never in a file in Git. The application never shows, logs or records it in the audit history |
| `OIDC_PROVIDER_NAME` | The name on the button, "Sign in with <name>" (default "single sign-on") |
| `OIDC_SCOPES` | Space-separated scopes; must include `openid` (default `openid profile email`, used only for a label the person and administrators recognize the link by) |
| `OIDC_TOKEN_AUTH_METHOD` | `client_secret_basic` (default) or `client_secret_post` |
| `OIDC_PROMPT` | Sent at each sign-in: `login` (default) asks the provider to authenticate the person every time, so a session someone left open at the provider is not used; empty leaves it to the provider. Linking always sends `login` |
| `OIDC_ENDPOINT_HOSTS` | Comma-separated host names the provider's endpoints may use besides the issuer's own host, where its discovery document names another host for the token endpoint or the keys |
| `OIDC_SECOND_FACTOR_AT_PROVIDER` | `false` (default): the account's authenticator app is still asked for after the provider, and the laboratory's second-factor rule applies. `true`: the laboratory states that its provider asks every linked person for a second factor itself, so the application does not ask again and the rule does not hold such a session. Set it only if the provider enforces that |

The application reads the provider's discovery document from
`<issuer>/.well-known/openid-configuration` once a process and again after a day, and its keys when
a token names a key it has not seen. The document must name `OIDC_ISSUER` as its issuer, and every
endpoint (authorization, token, keys) must be https, also on loopback and on a host listed in
`OIDC_ENDPOINT_HOSTS`, on the issuer's host or such a host; only a plain http loopback issuer with
`DEBUG` on may have plain http loopback endpoints.

There is no single time limit for a whole discovery, keys or token request. The system resolver
looks up the provider's name under its own time limit.
Each address tried gets up to 10 seconds to connect. The TLS handshake, each wait for response
headers and each read of the body also get up to 10 seconds. The application accepts only an
uncompressed body of at most 1 MiB. It never follows redirects. No answer in time, no
connection, a redirect, a server error (5xx) or a larger answer means the provider is unavailable:
the person is told single sign-on is not available right now, the sign-in log records
`signin.sso_unavailable`, and this server process waits 30 seconds before asking the provider again.
Restart the application after changing any of these settings. ID tokens must be signed with an asymmetric
algorithm (RS256 and the like); HS256 and unsigned tokens are refused, as is a subject that is not 1
to 255 ASCII characters.

Each staff member links their own account on Single sign-on in the account menu, after confirming
it is them; nobody can link another person's account, and no account is created, changed or given
a role by the provider. The link is the provider's issuer and subject, never an email address.
Links are kept in `accounts_singlesignonlink`; the database refuses to delete one or change what it
links, and an ended link stays with when it ended. A link made with another issuer signs nothing
in: after moving to another provider, people unlink and link again. A superuser ends a person's
link on the account's page in the admin console. Unlinking does not end sessions already open: use
End sessions there for that.

To turn single sign-on off, remove the three settings and restart. The links stay, and sign in
again only if the same issuer is configured again.

## Browser security headers

The default Content Security Policy restricts resources to the application's origin.
The Permissions Policy disables camera, microphone, geolocation, payment and USB access.
`CONTENT_SECURITY_POLICY` replaces the entire policy. Review any replacement before deployment.

## Request size

The application rejects declared bodies larger than `MAX_REQUEST_BODY_BYTES` (12 MiB
by default). Configure a body-size limit at the reverse proxy to cover requests without
a declared length. Stored files are also checked for type, count and size in the application.

## HTTPS policy

With `DEBUG=false`, HTTP redirects to HTTPS and cookies are secure. The default
`SECURE_HSTS_SECONDS` is one hour. Increase it once every applicable host works over HTTPS.
Enable `SECURE_HSTS_INCLUDE_SUBDOMAINS` only if all subdomains support HTTPS.

## Email

Production mail is disabled until configured, and the configuration is provider-neutral: set
the SMTP values in [.env.example](../.env.example) and verify delivery with a test account.
Store credentials in the host's secret settings. Set `PUBLIC_URL` to the external HTTPS origin
so sign-in links reach the correct deployment. "Email me a sign-in code" and password reset by
email are offered only once a real `EMAIL_BACKEND` is set.

Security notices cover changes to sign-in factors, new recovery codes and a password marked as
compromised. Each names the laboratory, username, change and time. It includes no code or secret.

A new report version also records a [report email](workflows.md#report-emails) per eligible
address. Before deploying the change, review the submitting organizations' **Results and reports**
contacts, their sites and portal grants. Stop the old scheduler before the web service can
record any report notices. Old workers cannot handle them. Run `python manage.py migrate`,
upgrade the web service and restart scheduled jobs with the same release. Past releases generate
no notices. Stop scheduled jobs again before rolling back. Keep the new schema and leave the
scheduler stopped until a compatible worker can handle any waiting report notices. A migration
guard protects existing routes, preferences and history.

Check waiting notices before rotating `SECRET_KEY`. The deployment does not load fallback
keys from the environment. If a waiting report notice can no longer verify the original address
after rotation, its next attempt marks it **Not sent**.

The report link uses `PUBLIC_URL`, then `RENDER_EXTERNAL_URL`, then a non-local
`ALLOWED_HOSTS` entry over HTTPS. Use an HTTPS base address without credentials, query or
fragment. Local development with `DEBUG` also permits HTTP on loopback. An invalid address
leaves delivery waiting for a retry. Seeding, the public demonstration and submissions with
any demonstration specimen record report notices as **Not sent**.

Each notice is recorded with the change and sent after it commits.
An SMTP failure leaves the change in place. The notice waits and the
scheduled jobs retry it. The `veterinary_lims.notifications` logger records each failed attempt
with the notice id, the account id when present and the error's class, never an address or the
server's message. Administrators see failed notices and those waiting to be retried on the
Scheduled jobs page. With `EMAIL_BACKEND` set to the dummy backend, notices are recorded as not
sent and are never sent later, even after mail is configured. `EMAIL_TIMEOUT` (10 seconds by
default) bounds how long a send waits for the mail server. The attempt right after a change stops
at the first notice the server does not take, and once one timeout has been spent, so a slow
server delays a save by about one timeout, and the rest wait for the scheduled jobs. A run of
`send_notices` stops after three failed sends in a row and leaves the rest for the next run.

## Scheduled jobs

Run `python manage.py run_scheduled_jobs` every five minutes from the host's scheduler, with the
same image, settings and database as the web service. Each run handles the following jobs.

- `dispatch_exports` makes queued report files available to administrators in **Export outbox**.
  The first local handoff, resends and automatic retries all need the scheduler. Without it,
  exports stay in the queue. The files stay in the laboratory's installation.
- `send_notices` sends waiting email notices and retries failures. Without the scheduler, the
  application still attempts to send a notice right after each change.
- `remove_kept_typing` removes typing kept across a sign-out after 24 hours. After those 24
  hours the application no longer offers it back, even if it remains in the database until a run.
- `close_indicators` closes completed months for Laboratory indicators. Without the scheduler,
  unclosed months show a live preview.

The first indicator run closes the last twelve full calendar months in the laboratory time
zone. Each later run fills missing months, including gaps after a long interruption. It uses
the records, calendar and targets available when it runs. A close after the first day of the
following month is marked **Catch-up**. Check the actual dates in **Count history**. Each
month commits separately. A busy month waits for the next run. To resume after a failure,
run `python manage.py run_scheduled_jobs --job close_indicators`. Existing counts stay intact.

The jobs are registered in `jobs/registry.py`.

- Overlap is safe: a run that starts while another holds the lock prints that nothing was done and
  exits normally.
- A failed job exits with an error status, so the scheduler can alert. The `veterinary_lims.jobs`
  logger records each job's counts and any error's class and frames.
- The Scheduled jobs page (Setup) shows each job's last run and warns when no run started in the
  last 30 minutes. It has no settings.
- Use `--job <name>` to run one job by hand, for example `--job send_notices`.

On Render, a cron job with the web service's image works: schedule `*/5 * * * *`, command
`python manage.py run_scheduled_jobs`, and the web service's `DATABASE_URL`, `SECRET_KEY`,
`TIME_ZONE` and mail settings. It is a separate paid service that `render.yaml` does not create.
Deploy it from the same release as the web service.

## Logs

`veterinary_lims.request` records the generated request ID, HTTP method, matched route, status
and duration. Use the `X-Request-ID` response header to correlate an error. Change events
(`core_auditevent.request_ref`) and access records (`core_accessrecord.request_ref`) keep the same
ID, so a log line can be matched with what that request changed or read.
`veterinary_lims.signin` records sign-ins, failures, explicit sign-outs and sessions ended by the
session limits (`signout.inactivity`, `signout.maximum`), a deactivation (`signout.deactivated`),
a new password (`signout.new_password`), the person from another of their sessions
(`signout.signed_out_elsewhere`), a superuser (`signout.administrator`) and a password marked as
compromised (`signout.password_compromised`). For single sign-on it records an answer from the
provider that was not accepted or an identity that signs nothing in (`signin.sso_refused`, with a
fixed word for why) and a provider that could not be used (`signin.sso_unavailable`, with the
step). Under the product's logging configuration (`config/logging.py`) no log line holds a token, a
code, the PKCE verifier or anything the provider says about the person: Authlib's exchange logging
is switched off whatever level is set, and Django's `django` loggers stay at INFO, so the SQL Django
logs only at DEBUG with `DEBUG` on, which a release refuses (`check --deploy`), is not written. A
deployment that raises those loggers to DEBUG writes what the database is sent, the identity at the
provider among it. Treat usernames as personal data. Set access and
retention limits for platform and proxy logs too. Keep credentials, bodies, URLs carrying tokens
and personal data out of operational logs.

## Software bill of materials

Each release published on GitHub carries a software bill of materials (SBOM) of the container
image, in SPDX and CycloneDX formats, and each image scan keeps one for 90 days
([What is checked](../SECURITY.md#what-is-checked)). It lists the operating-system packages,
Python, and the Python and browser packages in the image. An image built later, by you or by a
host that builds from the Dockerfile, can contain newer operating-system packages from the
updated base image. To describe what you run, generate an SBOM from your own image and scan it,
from a checkout of the release you deploy (its `.syft.yaml` and `.grype.yaml` apply):

```sh
mkdir -p build
syft scan docker:veterinary-lims:local --config .syft.yaml --output cyclonedx-json@1.6=build/veterinary-lims.cdx.json
grype sbom:build/veterinary-lims.cdx.json --config .grype.yaml
```

The project's checks cover its source and image, not your host, configuration or network.

## Public demonstration

Use a dedicated deployment with synthetic data. To display shared sign-in credentials,
run `seed_demo --announce-accounts` with a public `DEMO_PASSWORD` and a different,
private `DEMO_ADMIN_PASSWORD`. The seed checks that announced accounts have the expected
permissions, organization and site access. It publishes credentials only when it can verify
that the demonstration was initialized from an empty database.

For a scheduled reset, set `ALLOW_DEMO_RESET=true` **only on the demonstration reset job**.
The reset (`reset_demo --noinput --announce-accounts`) erases application records, including
sessions, sign-in history, audit history and access records, and reseeds in one transaction. It
requires an empty or sealed demonstration database and matching migrations. A laboratory
initialized with `setup_lab` is ineligible. `DEMO_RESET_NOTE` is the last sentence of the sign-in
page announcement.

`render.demo.yaml` defines an optional paid cron job (`openbga-veterinary-lims-demo-reset`) for
an existing demonstration web service and database. The job shares their source revision,
database connection and signing key. Set both demo passwords when configuring it. Its default
schedule is 08:00 UTC daily. Change the schedule and the public reset notice together. A regular
deployment uses `render.yaml`; its deploy button creates no reset job.

Deploy each release to the web service and reset job together. If using automatic deploys,
point both services at the same branch and enable deployment after CI passes. A web deploy
applies migrations. Seed changes take effect on the next demonstration reset.

The project's [public demonstration](https://openbga-veterinary-lims.onrender.com/) follows
`develop` on both Render services, the web service and the reset job, each deployed
automatically once the commit's GitHub checks pass (deploy trigger `checksPass`). On a push to
`develop` the checks are the secret scan and the `deploy check` job in `checks.yml`: it builds the
image, migrates an empty database, runs `reset_demo --noinput --announce-accounts` and checks
that the server answers on `/health/` and `/ready/`. If it fails, or a newer push cancels it,
Render does not deploy that commit and the demonstration stays on the last one that passed. The
application checks run on pull requests into `main`. The branch and trigger are set on the Render services, not in `render.yaml` or
`render.demo.yaml`: those templates stay on `main` with automatic deployment off for
laboratories. Keep both demonstration services on the same branch and trigger, because the reset
job refuses a schema from another release. After a push to `develop`, both services should
report that commit as live; seed changes appear after the next reset.
