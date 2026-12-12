# Report data with necropsy cases

A release containing reviewed gross findings uses `vl.report-data/7`. It retains the
[ordinary fields](report-data-v1.md), any [amendment](report-data-v2.md) and any
[printed image captions](report-data-v5.md). Read the schema on each version independently.

The gross findings are the reviewed text result in `specimens[].tests[].lines[]`.
Its test adds a `case` object. The time of first entry stays the same across corrections.
The `summary` field is `null` until the summary has a current independent signature.
A final report includes a signed summary for each case.

```json
{
  "case": {
    "first_recorded_at": "2026-11-09T08:42:00-05:00",
    "summary": {
      "text": "Example summary Alder",
      "signed_by": "Ellis Finch",
      "signed_at": "2026-11-10T09:20:00-05:00"
    }
  }
}
```

The [results CSV](report-data-v1.md#results-csv) places a signed summary immediately
after the gross findings. Its `component_code` is empty, `component_name` is
`Case summary`, and `result` holds the signed text. The signer and time appear in
`reviewed_by` and `reviewed_at`. Section results remain on their own tests.
The disposition, drafts and private reasons stay out of all client copies.
