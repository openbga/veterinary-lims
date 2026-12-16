---
date: 2026-12-12
type: added
impact: high
title: Record supplied culture findings
area: Result entry
link: results:worklists
---
A reviewed finding can show a pending identification on a preliminary report. A later amendment keeps the earlier version available.

## Technical notes

Run `python manage.py migrate` before serving the updated application. Update all entry
and release processes before using the new result kind. Existing orders and reports keep
their original copies. The migrations refuse to discard findings, their history or the
catalog entries they use.

The laboratory supplies separate amount and identification lists. Fresh and reset
demonstrations include invented local codes and an open **DEMO-FIND** order.
