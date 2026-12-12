---
date: 2026-12-12
type: added
impact: high
title: Record and sign necropsy cases
area: Results
---
Release independently approved gross findings in a preliminary report and include a signed case summary with the section results.

## Technical notes

Run `python manage.py migrate` before serving requests. Use specimen type code `BODY` and an order with one text component. Existing orders stay unchanged. Case versions use `vl.report-data/7`. Rollback is blocked once a case exists.
