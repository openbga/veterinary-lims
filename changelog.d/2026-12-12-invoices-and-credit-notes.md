---
date: 2026-12-12
type: added
impact: high
title: Issue invoices and credit notes
area: Invoices
link: billing:invoices
---
Billing staff and administrators can issue numbered PDFs for ready charges and credit individual lines without changing the original invoice. An invoice period ends on the laboratory’s today at the latest, and a selection that totals below zero is refused in favour of a credit note.

## Technical notes

Apply billing migration 0002 and drain older billing writers before first issue. The migration adds no retrospective invoices. Keep the schema on code rollback. Older billing screens can show issued work as ready. Resume billing on the current version. The migration refuses reversal once issued documents or their history exist.
