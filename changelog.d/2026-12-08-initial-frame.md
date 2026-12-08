---
date: 2026-12-08
type: added
impact: high
title: OpenBGA Veterinary LIMS first frame
highlight: true
---
Staff sign in to the laboratory's workspace, keep the laboratory profile, manage client organizations with their sites, contacts and portal accounts, and publish announcements. Client portal users sign in to their own organization's workspace. Administrators manage accounts, roles, sign-in security and session limits.

## Technical notes

For a local trial, start the Docker Compose app profile and run seed_demo. For a laboratory installation, configure PostgreSQL, run the migrations and use setup_lab to create the laboratory and its first administrator.
