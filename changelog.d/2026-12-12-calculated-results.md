---
date: 2026-12-12
type: added
impact: high
title: Calculate results from two inputs
area: Tests
link: catalog:test-list
---
Supervisors can set a formula and rounding rule. Saving either input recalculates the result
and keeps the working in the order's history.

## Technical notes

Run `python manage.py migrate` before serving the updated application. Earlier orders and
results keep their original values. Catalog 0010 and results 0006 refuse reversal while their
respective calculations or history exist.

No formulas ship with a new laboratory. Fresh and reset demonstrations include an invented
ratio under **DEMO-CALC**.
