---
date: 2026-12-22
type: changed
impact: medium
title: Record histories list the newest entry first and say what each correction changed
highlight: true
---
Every **History** panel now starts with the newest entry, or the oldest if you choose **Oldest
first** under **Order**; the choice is kept for your account. Filter the entries by
**Corrections**, **Decisions** or **Orders and results**, each with its count. The panel lists the
latest five, then **Show all**. Each entry names what happened and who did it, then the time. A
correction lists each changed field under **Field**, **Was** and **Now**, with its **Reason**, and a
correction to an animal's or group's species, sex, date of birth or estimated age, or to an
accession's or specimen's collection date, says **Changes the interval basis**.

## Technical notes

The order is a per-account preference (`history.order` in the existing user preferences); no
migration. The panel's filters and the latest-five view need JavaScript; without it every entry is
listed and the order is saved with the form's **Show** button.
