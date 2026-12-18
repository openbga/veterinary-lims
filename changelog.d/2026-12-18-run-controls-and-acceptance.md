---
date: 2026-12-18
type: added
impact: high
title: Record control values and accept or reject runs
area: Runs
link: runs:list
---
Supervisors set control materials with the lab's ranges. Someone other than the operator accepts a run before its results are reviewed, or rejects it so its orders run again.

## Technical notes

Run `python manage.py migrate` before serving the updated application (runs 0002). Orders already
on a run that is not decided wait for its acceptance before review: accept or reject such runs
after upgrading. Fresh and reset demonstrations add an invented chemistry control material and a
chemistry run waiting for acceptance.
