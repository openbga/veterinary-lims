---
date: 2026-12-12
type: added
impact: high
title: Record and report titres
area: Tests
link: catalog:test-list
---
Enter reported dilutions, including values with `<` or `>`. Reports keep the dilution and
its interpretation under the laboratory's species cutoffs.

## Technical notes

Run `python manage.py migrate` before serving the updated application. Earlier orders and
results keep their original values. The catalog and results migrations refuse reversal
while their respective titre records or history exist.

No series or cutoffs ship with a new laboratory. Fresh and reset demonstrations include
an invented example under **DEMO-TITRE**.
