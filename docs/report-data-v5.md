# Report data with pictures

The JSON schema is `vl.report-data/5` for a released copy with pictures and no reviewed case.
[Reviewed cases](report-data-v7.md) use version 7 with the same caption fields.
It keeps the [ordinary report fields](report-data-v1.md) and includes the
[amendment object](report-data-v2.md) for a correction.

Each reviewed test with pictures adds `images` under `specimens[].tests[]`. The array
contains one object per printed picture in report order. Its only field is `caption`,
the approved text. Tests without pictures omit `images`.

```json
{
  "images": [
    { "caption": "Example diagram with a blue square and a gold circle." }
  ]
}
```

Open the PDF for the pictures. The JSON contains no picture bytes, file names, links or
file identifiers. Staff-only captions and original file metadata stay out of every format.
The [results CSV](report-data-v1.md#results-csv) has no picture columns or additional rows.

Read the schema on each version independently. An amendment that removes the last picture
can use an earlier schema. Downloading the previous version still returns its original files.
