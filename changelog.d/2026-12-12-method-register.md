---
date: 2026-12-12
type: added
impact: high
title: Approve methods before ordering tests
area: Method register
link: catalog:method-list
---
Staff can see each method's evidence, approval date and approver. Every test in a new order needs an approved method. If the test revision changes while approval is open, the approver reviews it again.

## Technical notes

Plan an interruption to ordering. Back up the database and stop older processes before
applying catalog migrations 0021 and 0022. They preserve existing orders and revisions
and grant no approvals. A supervisor records the method and evidence for each active test.
A different supervisor or pathologist approves it. Check each panel member before resuming
orders. A reason for an exception to the catalog cannot replace method approval.
Remove the obsolete `ORDER_TESTS_WITHOUT_METHOD` setting if present. It has no effect.

Orders keep the method on the ordered test revision after replacement or retirement. The
database refuses to reverse these migrations once the register has records, files or audit
history. See [Introduce the method register](docs/operations.md#introduce-the-method-register).
