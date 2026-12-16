---
date: 2026-12-12
type: added
impact: high
title: Submit requests through the client portal
area: Submission requests
link: submissions:list
---
Clients can print a numbered requisition. Client services can compare the request with what arrived and record differences at receipt.

## Technical notes

Run `python manage.py migrate` before serving the new pages. The submissions migration adds
a request counter, the original requests and PDFs, and their separate receipt records. Reversal
is refused while these records or their audit history exist.
