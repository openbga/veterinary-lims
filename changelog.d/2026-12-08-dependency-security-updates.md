---
date: 2026-12-08
type: security
impact: high
title: Django security release and tooling updates
---
The bundled Django is now 5.2.20, a security release. Deployers should update to this version.

## Technical notes

Django 5.2.20 fixes seven security issues (two rated high, one moderate and four low by the Django project) and one bug. They include SQL injection in the `range` and `in` lookups and cross-site scripting in the `truncatechars_html` filter. The full list is in the [Django 5.2.20 release notes](https://docs.djangoproject.com/en/5.2/releases/5.2.20/).

The locked PyYAML (6.0.4) and Ruff (0.17.6) versions and the uv image in the Dockerfile (0.13.13) were also updated, along with the pinned GitHub Actions used by the checks. No migration or setting changes are needed. Rebuild the image to pick up the new versions.
