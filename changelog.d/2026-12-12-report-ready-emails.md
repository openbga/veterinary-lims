---
date: 2026-12-12
type: added
impact: high
title: Get an email when reports are ready
area: Reports
link: portal_reports:accessions
---
Portal accounts and Results and reports contacts can receive a portal link for each released version. The email carries no results.

## Technical notes

Stop the old scheduler before upgrading. Run `python manage.py migrate`, update the web service
and restart scheduled jobs on the same release. Old workers cannot handle report notices.
Stop the scheduler again before rolling back and keep the schema and existing notices.
The migrations add report notice routes and account preferences and allow a contact without
an account to receive a notice. Existing releases generate no email. Review contact responsibilities
and site assignments before enabling delivery. Set `PUBLIC_URL` to the portal's external HTTPS
origin. Portal accounts start with report emails on and can turn them off in Preferences.
The demonstration keeps report emails off.
