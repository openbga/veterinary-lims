---
date: 2026-12-18
type: added
impact: high
title: Set up runs and plate layouts and enter results down a run
area: Runs
link: runs:list
---
Staff gather the open orders of one test into a run for a set-up day, with the instrument and the operator, as numbered positions or a 24, 48, 96 or 384-well plate with named controls. The run sheet downloads as CSV or PDF, and results are entered one line at a time down the run.

## Technical notes

Run `python manage.py migrate` before serving the updated application (runs 0001). The new `runs`
app keeps an order on at most one run at a time, keeps every run and position as recorded, and
records removals with a reason. Fresh and reset demonstrations include one invented run on a
96-well plate with a positive and a negative control.
