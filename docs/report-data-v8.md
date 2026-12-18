# Report data with antimicrobial susceptibility

A release containing a reviewed susceptibility result uses `vl.report-data/8`. It retains the
[ordinary fields](report-data-v1.md), any [amendment](report-data-v2.md), any
[printed image captions](report-data-v5.md) and any [necropsy case](report-data-v7.md). Read the
schema on each version independently.

The susceptibility is a line in `specimens[].tests[].lines[]` on the isolate's specimen. Its
`value` is a one-line summary (drug code, value and interpretation per drug). The line adds a
`susceptibility` object with the table the report prints:

```json
{
  "susceptibility": {
    "isolate": "26-000123-1.1",
    "organism": "Example organism X",
    "measure": "MIC",
    "unit": "µg/mL",
    "rows": [
      {
        "drug": "Example drug X1",
        "value": "≤1",
        "interpretation": "Susceptible",
        "breakpoint": "Example organism group X · S 2, R 8 · Example table, Edition 1",
        "note": ""
      },
      {
        "drug": "Example drug X3",
        "value": "16",
        "interpretation": "No interpretation",
        "breakpoint": "",
        "note": "No interpretation: no breakpoint in use for this species, organism and drug."
      }
    ]
  }
}
```

`organism` is empty when the isolate had no single identification when the value was saved.
`breakpoint` describes the breakpoint the value was interpreted with, as it was then: organism
group, body site when it has one, limits, document and edition. It is empty when none applied,
and `note` says why.

The [results CSV](report-data-v1.md#results-csv) follows the line's row with one row per drug.
Its `component_code` is the line's code, `component_name` the drug, `result` the value and
`unit` the unit. `flag` holds the interpretation and `reference_interval` the breakpoint used, or
why there is none.
