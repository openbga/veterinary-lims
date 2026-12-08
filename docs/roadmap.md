# OpenBGA Veterinary LIMS roadmap

The roadmap is being written by the scope lead and will replace this page. It will list planned
work in batches that a scheduled run can take items from, each with its acceptance checks.

## What the repository delivers now

The frame, which later work builds on:

- Sign-in with an optional or required second factor, roles and explicit capabilities, session
  limits, sign-in history, deactivation records and the account administration console.
- The laboratory profile (certificates, logo, privacy and security contacts, laboratory director),
  the security settings page and the record retention statement.
- Client organizations with parent organizations, sites, contacts, portal accounts and portal
  access limited to the organization or to listed sites, a staff timeline of an organization's
  changes and the portal home page.
- Announcements, What's new and the changelog, per-page help, and the phone layout in both themes.
- Scheduled jobs and an email outbox with retries, and file storage with content inspection for
  record kinds that feature work registers.
- A resettable public demonstration with synthetic records.

Accessioning, specimens, tests, results, review and reports are not in the repository yet. See the
[product scope](product.md) for the intent and [architecture](architecture.md) for the design the
planned work builds on.
