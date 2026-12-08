# OpenBGA Veterinary LIMS product scope

The full product scope is being written. This page states the intent the project starts from and
will be replaced by the scope when it is ready. Until then, [roadmap](roadmap.md) says what the
repository contains and [architecture](architecture.md) describes how it is built.

## Who it is for

Veterinary diagnostic laboratories in the United States of small and medium size: private and
independent reference laboratories, university and state diagnostic laboratories or single
sections of them, and specialty laboratories. In-clinic analyzers and practice management are
other products' work. One deployment serves one laboratory; there is no shared tenancy. The
software is licensed AGPL-3.0-only.

## The core record

A submission (accession) from a client for one animal, several animals or a group (a herd, flock,
pen or tank), with its specimens, the tests ordered from each laboratory section, results,
independent review and a versioned report that the client receives through a portal. Clients are
veterinary practices, producers, animal owners and agencies. This record is planned work: this
repository does not contain it yet.

## Species matter everywhere

Reference intervals, test menus, units and report wording depend on species, and often on age and
breed. The planned record carries species from the first step and does not treat it as a label.

## Personal data

Animal records are not human patient records, and the product does not claim that any human
privacy rule governs them. Animal owners and submitters are still people. The product holds only
the contact details the work needs, keeps sensitive values out of email, logs and audit payloads,
and records who read what where a laboratory must be able to trace it. Everything in the
repository, the demonstration, tests and screenshots is synthetic.

## Phone use

Staff and client pages work one-handed on a phone and in light and dark themes
([UI standards](ui-standards.md), section 13).

## Claims

The software records what people did and refuses steps taken out of order. It does not make a
laboratory accredited, compliant or validated, and nothing in the product or its documentation
says so. Each laboratory sets its own policies and decides which rules apply to it.

## Email

Mail configuration is provider-neutral (SMTP settings in [.env.example](../.env.example)). The
public demonstration runs without email.

## What exists now

The frame: sign-in with a second factor, roles, session limits and sign-in history, the
laboratory profile and security settings, client organizations with sites, contacts and portal
accounts, announcements, scheduled jobs and file storage for records that feature work adds. See
[workflows](workflows.md).
