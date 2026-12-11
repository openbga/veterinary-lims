---
date: 2026-12-10
type: added
impact: high
title: Release preliminary and final reports
area: Accessions
link: accessions:list
---
A holder of Can review and release results releases an accession's report from the Reports panel
on the accession's page, in numbered versions: the accession number, R and the version's number
(`26-000123-R1`, `26-000123-R2`), never given twice. A version is preliminary while a test ordered
is not reviewed yet or a specimen is not decided, and lists those tests as pending without their
values; it is final once every test is reviewed or cancelled and every specimen accepted or
rejected, and names the preliminary versions it replaces. The release page shows exactly what the
version will hold; a release is refused, with nothing saved, when a test is reviewed or returned, a
detail changes or another version is released while the page is open, when nothing changed since
the last version, when there is nothing to report yet (no reviewed test, cancelled order or
rejected specimen), and for a cancelled accession; a PDF that cannot be made refuses the release
with a message. A version after the first needs new laboratory work since the last one (a test
reviewed, an order it reports as pending cancelled, or a specimen decided that lets the report be
final); a changed detail alone waits for amended reports (a later item).

A released version is a frozen copy of what it reports and a PDF made from that copy, each with
its SHA-256 checksum, and it never changes. The PDF prints the laboratory's name and address; the
report number, the kind and the page number on every page; the submitter and the owner; the
animals with species, breed, sex and age at collection; the collection premises with its premises
identification number and location identifier; the specimens with their collection and receipt
dates, a derived specimen (an aliquot, block or slide) under the specimen it was made from, its
results with the deviation statement of the specimen as received; rejected specimens with their
reasons and deviation statements; each test with its values, units, reference intervals, flags and
comment, the panel it was ordered from and who reviewed it; who released the version; and a clear
end of report. Every staff role reads each version on its own page and downloads its PDF,
and each download is recorded.

The accession's status follows its released versions: Preliminary once a version is released,
Final once the final version is, and Preliminary again from a test ordered after the final version
until a version reports it; the Accessions list shows and filters both. An accession with a released
version is no longer cancelled. The Accessions list gains the filter Report: Reviewed, not yet
released, for accessions with a reviewed test that no released version reports, and the
dashboards of holders of Can review and release results count them as Reviewed, not yet released,
with the oldest review. Deviations without client consultation now counts only accessions with no
final report; the Specimens list gains the filter Final report. The demonstration has a recheck
accession with a preliminary and a final version, and its first accession waits to be released.

## Technical notes

Migration `accessions.0050_report_statuses` adds the statuses Preliminary and Final (reversing it is
refused while accession records exist). New app `reports` with migrations `reports.0001_reports`
(tables) and `reports.0002_report_rules`
(database rules: versions and the orders they report are kept as written; numbers
without a gap; checksums, kinds and the versions replaced agree with the accession when written).
Reversing either refuses while a version, its rows or its history exist. The PDF is drawn with
ReportLab, already a dependency; no package is added.
