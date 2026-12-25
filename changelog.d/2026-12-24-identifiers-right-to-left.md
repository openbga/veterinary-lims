---
date: 2026-12-24
type: fixed
impact: high
title: Microchip and report numbers read correctly in Arabic and Urdu
area: Accounts
link: account-language
---
In Arabic and Urdu, a number written in groups was shown with its groups in reverse: the microchip
985 112 000 777 001 appeared as 001 777 000 112 985, and the report 26-000012-R1 was out of order too.
The stored numbers, printed labels and report PDFs were not affected.

Identifiers now keep the order they were entered in, in lists, on record pages, in History, in the
client portal and in the field while someone types. If you identified an animal or a report from an
Arabic or Urdu page before this release, check the number again.
