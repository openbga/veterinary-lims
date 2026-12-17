# Amended report data

An amended report without pictures has the JSON schema `vl.report-data/2`. Its fields follow the
[version 1 report format](report-data-v1.md) with one addition, the `report.amendment`
object. The report's `kind` still tells you whether it is preliminary or final.

| Field | Contents |
| --- | --- |
| `base` | Number of the earlier report this amendment corrects. It is the last report in `report.replaces`. |
| `reason` | The reason printed on the amendment. |
| `changes` | An array of the changed items in printed order. Each string names a detail or a specimen, test and result line. |

The object describes only the correction made in this version. A second amendment names
the first amendment as its base. A later ordinary release without pictures uses version 1
even when it replaces an amendment. [Reports with pictures](report-data-v5.md) use version 5
and retain the amendment object when applicable. Use the schema in the downloaded file to
choose how to import it.

The [results CSV](report-data-v1.md#results-csv) keeps the same columns and one row per
reviewed result line. Match `report_number` to `report.code` in the JSON to read the
reason and list of changes. The portal and staff downloads use the same release copy.
