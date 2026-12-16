---
date: 2026-12-12
type: added
impact: high
title: Price lists and accession charges
area: Charges
link: billing:charges
---
Billing can publish prices, find unpriced orders and see which charges a final report made ready to invoice. A credit cannot exceed the accession’s priced total, and the price list form names any later-dated list.

## Technical notes

Run migrations before switching order and release traffic to the new application. The billing
tables start empty. Earlier orders keep their history without automatic charges. No prices are
supplied. The first price list sets the laboratory currency. To roll back the application,
keep the new tables. Reversing the migration is refused once billing history exists.
