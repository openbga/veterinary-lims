---
date: 2026-12-25
type: fixed
impact: high
title: Results and intervals read correctly in Arabic and Urdu
area: Accounts
link: account-language
---
In Arabic and Urdu, English text that starts with a number or a sign was shown out of order. The
result <10 U/L appeared with its sign after the number, the interval 10 to 95 U/L as
"to 95 U/L 10", and a credit of -1.05 as "1.05-". Ages, dates with a time and street addresses were
affected too. The stored results, printed labels and report PDFs were not.

This text now reads as it does on an English page, still aligned to the right. If you read a result
or an interval from an Arabic or Urdu page before this release, check it again.
