# Released report data

Staff select **Download JSON** or **Download CSV** on a report version page. Clients
open **Actions** on a version's row on the portal submission page and choose **JSON** or **CSV**. The
downloads follow the same access rules as the PDF. Downloading any format of the current
version clears that report from **New reports** for the account that downloaded it.

Both files are generated from the copy frozen at release. Downloading the same format of
the same version produces the same bytes after a correction or a subsequent release.
For example, `26-000123-R1.json` and `26-000123-R1-results.csv` still describe R1 after
R2 is released. Arrays and rows follow the order recorded at release.

The version 1 JSON below describes ordinary releases without pictures. An [amended report](report-data-v2.md)
without pictures uses version 2. A [report with pictures](report-data-v5.md) uses version 5
and carries their captions. A [reviewed case](report-data-v7.md) uses version 7, including
when it has pictures. A [reviewed susceptibility](report-data-v8.md) uses version 8. All versions
use the same results CSV columns. A later amendment leaves
earlier files in their original formats.

## JSON copy

The UTF-8 attachment has media type `application/json` and a top-level `schema` of
`vl.report-data/1`. Check this value before importing. A change to the shape or meaning
of the data files uses a new schema version.

| Field | Contents |
| --- | --- |
| `report` | `code`, `number`, `kind` (`preliminary` or `final`), `released_at`, `released_by` and `replaces` (an array of earlier `code` and `kind` pairs, oldest first). |
| `laboratory` | `name`, `address` (an array of text lines), `phone` and `email` as shown on the report. |
| `accession` | `number`, `client_reference`, `purpose`, `priority`, `collected_on` and `received_at`. |
| `submitter` | `organization`, `site`, `veterinarian` and `licence` as shown on the report. |
| `owner` | The printed owner name, if supplied. |
| `premises` | `site_name`, `premises_number`, `location_identifier`, and the Boolean `demonstration` for demonstration identifiers. `null` when the report has no collection premises. |
| `animals[]` | `place` (the report's animal number in the table), `number` (the printed animal identifier), `name`, `species`, `breed`, `sex` and `age` as reported at collection. |
| `specimens[]` | `code`, `animal` (the matching animal's `place`), `type`, `collected_on`, `received_at`, `decision`, `decision_label`, `statement` (deviation on receipt), `rejection_reason`, `lineage` and `tests`. |
| `specimens[].lineage` | `kind`, `parent` (the parent specimen's `code`), `made_on` and `received_deviation` (the received specimen's `specimen` code and its `statement` when shown on the report). `null` for a received specimen or, in the case of `received_deviation`, when no inherited deviation is shown. |
| `specimens[].tests[]` | `code`, `name`, `state` (`reviewed`, `pending` or `cancelled`) and `panel` (`code` and `name` of the originating panel, or `null`). Reviewed tests also have `reviewed_by`, `reviewed_at`, `comment` and `lines`. |
| `specimens[].tests[].lines[]` | Component `code` and `name`, `value`, `unit`, `interval`, `flag`, `note` and the Boolean `demo` for a demonstration result. |

Dates use ISO 8601 calendar dates. Timestamps are to the second with their original
laboratory offset. Fields with no text use empty strings. The report version number and the animals' places
use JSON integers. Result fields are text so a qualifier, trailing zeros, a choice
label, a multiline observation or a **Not done** explanation retains its exact wording.
The data contains report identifiers as printed.

For a reviewed culture finding, `value` holds **Growth** or **No growth**. On a Growth
line, `note` keeps the numbered references, amounts and supplied identifications as printed.
A missing identification appears as **Identification pending**. The CSV keeps this wording
in the same result line's `note` column. This applies to both JSON versions.

For a signed narrative, JSON `value` and CSV `result` contain the printed headings and text,
with each diagnosis on its own line. **Diagnosis only** omits both descriptions and the
narrative comment. The separate test `comment` is unchanged. The name and time at sign-out
appear in `reviewed_by` and `reviewed_at`.

## Results CSV

The attachment has media type `text/csv; charset=utf-8`. It starts with a UTF-8 byte order
mark, then a header and one row per component of a reviewed test. Each signed case summary
adds one row. A version with no
reviewed results has the header alone. Columns appear in this order.

| Columns | Contents |
| --- | --- |
| `report_number`, `version`, `kind`, `released_at`, `accession_number` | Frozen report and submission identifiers and release details. |
| `animal_place`, `animal_number`, `animal_name`, `species` | The specimen's animal as the report's Animals table prints it: its place (the JSON `animals[].place`), its printed identifier, name and species. |
| `specimen`, `specimen_type`, `collected_on`, `received_at`, `parent_specimen` | Specimen details and, for a derived specimen, the parent specimen code. |
| `panel_code`, `panel_name`, `test_code`, `test_name` | Test details and the panel it was ordered from, if any. |
| `component_code`, `component_name`, `result`, `unit`, `reference_interval`, `flag`, `note`, `demonstration` | The reported component result and its remarks. The demonstration marker is `true` or `false`. |
| `comment`, `reviewed_by`, `reviewed_at` | Test comment and review, repeated for each component. |

Read with a CSV parser that supports comma separators, CRLF record endings, and double
quotes around fields that contain commas, quotes or line breaks. Quotes inside such a
field are doubled. Within a field, line breaks are kept as recorded.

Text cells beginning with a spreadsheet formula prefix, including after leading spaces,
or with a leading control or formatting character have one apostrophe prepended. The
formula prefixes are `=`, `+`, `-`, `@` and their full-width forms. A literal leading
apostrophe is also doubled. To recover the exact text for a program, decode with
`utf-8-sig`, parse CSV, then remove one leading apostrophe from any data cell that
begins with one. Keep the escape in place when opening the CSV in a spreadsheet.
