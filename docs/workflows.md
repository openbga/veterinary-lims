# OpenBGA Veterinary LIMS workflows

This guide follows the journeys the application supports today: signing in, setting up a
laboratory, client organizations and portal access, announcements, account administration and the
public demonstration. Accessioning, specimens, tests, results, review and reports are planned
work and are not described here ([roadmap](roadmap.md)). The Help drawer on each staff and portal
page lists its fields, actions, permissions and messages. A demonstration installation uses
synthetic accounts and records.

## Roles

A person's role decides what the menu shows and what the server allows. An account holds one or
more roles. Client portal accounts belong to one organization and hold no role.

| Role | Group name | What it does today |
| --- | --- | --- |
| Administrator | `admin` | Sets up the laboratory (profile, security settings, announcements, scheduled jobs) and does the work of every other role |
| Laboratory supervisor | `supervisor` | Creates and changes client organizations, sites, contacts and portal access |
| Client services | `client_services` | Creates and changes client organizations, sites, contacts and portal access |
| Technologist | `technologist` | Reads client organizations and the laboratory profile |
| Pathologist | `pathologist` | Reads client organizations and the laboratory profile |
| Billing | `billing` | Reads client organizations and the laboratory profile |

Capabilities are explicit permissions for steps that need a named person rather than a role. They
can be given to a person (with a last day) or to a role group in the admin console. This release
defines none. Staff and Superuser status open only the admin console, which is deployment-owner
work, and give no role.

## Signing in and accounts

Sign in at `/accounts/login/` with the account the laboratory issued; there is no public
sign-up. Users can add an authenticator app and save recovery codes from the account menu. Where
the laboratory requires a second factor of their account, they set it up at sign-in before
anything else. Password resets and emailed sign-in codes depend on the deployment's email
settings; the demonstration sends no email.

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
   Superuser status.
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
   site) and **contacts**. A contact needs an email address or a phone number, has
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

## What a portal account sees

A portal account signs in at the same page and lands on the portal home. It shows the
organization's details, the sites and contacts that the account's access allows, and the
laboratory's name, address and contact details. The account cannot change any of it; it asks the
laboratory. An account with no access set, or after its last day, sees no sites and only the
contacts who serve the whole organization. Staff-only notes and site instructions are never
shown. The portal has a top navigation bar and no sidebar.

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
`setup_lab --sync-timezone`. Email notices identify the change and tell the recipient to sign in;
they never carry record content. A notice is recorded with the change and sent after it commits;
a failure leaves the change in place and the scheduled jobs retry it. With email off, notices are
recorded as not sent.

## The public demonstration

The demonstration has example records for "Example Veterinary Diagnostic Laboratory": one staff
account per role (`demo_admin`, `demo_supervisor`, `demo_technologist`, `demo_pathologist`,
`demo_client_services`, `demo_billing`) and two portal accounts. `demo_client` belongs to a
companion-animal hospital and sees its whole organization; `demo_client_farm` belongs to a dairy
farm and sees one premises until a last day about three months ahead. The sign-in page lists the
shared accounts and their password; `demo_admin` keeps a private password. A daily job erases the
database and seeds it again, so nothing entered there lasts ([Public
demonstration](operations.md#public-demonstration)). Use synthetic data only.
