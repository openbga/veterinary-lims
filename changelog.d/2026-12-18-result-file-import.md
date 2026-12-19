---
date: 2026-12-18
type: added
impact: high
title: Import instrument result files onto a run with a saved mapping
area: Runs
link: imports:mappings
---
Supervisors save a mapping for each test: the separator, decimal mark, the row naming the columns, the column naming the specimen or well, and a long or wide layout. Staff import a CSV, tab-separated or Excel file onto a run. The preview shows what each row sets or why it is refused, including orders the person holds no current personal authorization to enter. The original file is kept with its checksum, and each imported result names its file and row. A file also enters again the values saved on a run that was not accepted, and an accepted or rejected run takes no file.

## Technical notes

Run `python manage.py migrate` before serving the updated application (imports 0001). The new
`imports` app keeps mappings as numbered versions, stores each imported file's bytes and SHA-256,
and links each value to the result revision it wrote. The database refuses changes or deletions
of these records and refuses to unapply the migration while any exist. Files are read without a
new dependency: text as UTF-8 up to 1024 KiB and 5,000 rows, and XLSX workbooks from their first
sheet, refusing any DOCTYPE or ENTITY and elements nested more than 32 deep. Fresh and reset demonstrations include one invented
mapping for the demonstration run's test.
