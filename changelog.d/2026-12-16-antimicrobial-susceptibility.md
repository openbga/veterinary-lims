---
date: 2026-12-16
type: added
impact: high
title: Record antimicrobial susceptibility on culture isolates
area: Breakpoints
link: catalog:breakpoint-list
---
Supervisors keep the laboratory's breakpoints by measure, species, organism group, drug and body site, each with its document and edition. Staff enter an MIC or zone diameter per drug on an isolate's order, and each value is interpreted when saved. The report prints a table per isolate with the breakpoint used.

## Technical notes

Run `python manage.py migrate` before serving the updated application (catalog 0020, results
0013 and 0014, reports 0022 and 0023). The product ships no breakpoints: published tables such as CLSI VET01S are
licensed, so the laboratory enters the rows it uses. A breakpoint never changes once saved; it is
ended with a reason and another added. Results keep a copy of the breakpoint they were
interpreted with. Machine-readable report copies that hold a susceptibility use the schema
`vl.report-data/8`. Fresh and reset demonstrations include an invented **DEMO-AST** order on a
demonstration isolate, with invented breakpoints marked as demonstration values.
