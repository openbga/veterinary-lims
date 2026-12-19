# Result files from OpenBGA Interface Engine

[OpenBGA Interface Engine](https://github.com/openbga/interface-engine) is a separate program that
runs on a computer beside the analyzers. It receives an analyzer's results over ASTM, AU or HL7 v2
and can write each message as a delimited file into a folder or an SFTP directory. Staff then
[import that file onto the run](workflows.md#import-a-result-file) with the test's saved mapping,
as they would a file the analyzer exported itself.

The LIMS does not listen for instrument protocols and does not collect files from the folder. A
person chooses each file, checks the preview and imports it.

## The tested example

[`docs/examples/interface-engine/`](examples/interface-engine/) holds a worked example with
synthetic records:

| File | What it is |
| --- | --- |
| `vet-lims-chemistry-analyzer-file.json` | An Interface Engine simulator scenario. The channel receives ASTM from a chemistry analyzer and writes a comma-separated file. A synthetic analyzer sends one specimen's glucose and albumin. It then sends a batch of two specimens, which the channel refuses. |
| `chemistry-26-000123-1-20261219134613-1.csv` | The file the engine wrote when the scenario ran. |

Both projects test the example. In an Interface Engine checkout (it was run at `develop`
`69f9b326`), `target/debug/packie-sim run <path to the scenario>` checks every byte of the file
and the refused batch. In this repository, `imports/tests/test_interface_engine.py` imports the
file with the mapping below and reads every line ending and byte order mark the engine can write.
The browser journey in `e2e/test_result_files.py` imports the file onto a chemistry run. The tests
replace only the specimen number with one on their run.

The file:

```text
Specimen,Test,Result,Units,Flag
26-000123-1,GLU,98,mg/dL,N
26-000123-1,ALB,3.1,g/dL,N
```

## Settings of the engine's destination

Use a `delimited_file` destination on a `folder` or `sftp` endpoint. These settings decide whether
the import can read the file:

| Setting | Use | Why |
| --- | --- | --- |
| `delimiter` | `,`, `;` or a tab | The mapping's separator offers these three. The import cannot read `\|`. |
| `charset` | `utf8` | The import reads UTF-8 text. A `latin1` file with an accented character is refused. |
| `header_row` | `true` | The mapping names its columns from a header row. With the engine's header this is row 1. |
| `quote` | `"` (the default) | A value holding the separator is quoted, and the import reads it. With `null`, the engine fails that delivery instead. |
| `line_ending`, `write_bom` | Any | The import reads CRLF, LF and CR line endings and ignores a byte order mark. |
| `on_exists` | `suffix` (the default) or `fail` | `append` writes the header again for each delivery into the same file. The import refuses that repeated row, because no specimen named `Specimen` is on the run, and refuses later rows for lines the file has already given. |
| `file_name` | Include `{sample_id}` and `{seq}`, for example `chemistry-{sample_id}-{date}{time}-{seq}.csv` | The import keeps the file's name and shows it beside each imported result. `{date}` and `{time}` are UTC. |
| `columns` | A `header` for each column | The mapping refers to the columns by their header text. Upper and lower case do not matter. |
| `max_file_bytes` | `1048576` | The import reads files of up to 1024 KiB. With this limit, the engine fails a larger file's delivery instead of writing a file that the import refuses. The engine's default is 20 MiB. |

With the endpoint's default `write_mode`, `atomic_rename`, the engine writes each file under a
hidden temporary name and renames it when the file is complete, so a person opening the folder
never sees half a file. The import also reads at most 5,000 rows, far more than one analyzer
message holds.

## The engine's mapping

The example writes one row per result record (`R`):

```json
{
  "require_single_group": true,
  "rules": [
    {"op": "for_each", "over": "R", "into": "col", "rules": [
      {"op": "copy", "from": "O.3", "to": "$.specimen", "required": true},
      {"op": "copy", "from": "$.3.4", "to": "$.test", "required": true},
      {"op": "copy", "from": "$.4.1", "to": "$.result"},
      {"op": "copy", "from": "$.5", "to": "$.units"},
      {"op": "copy", "from": "$.7", "to": "$.flag"}
    ]}
  ]
}
```

- **One specimen per message.** Keep `require_single_group: true`; the engine's default is
  `false`. Each row copies the specimen from `O.3`, which names the first order record of the
  message, so a batch upload of several specimens would be written with the first specimen's number
  on every row. With the setting on, the engine fails that delivery with `transform_error` and
  writes no file, as the scenario's second message shows. Run with the setting off, the same
  scenario wrote both glucose results of that batch under `26-000124-1`. Set the analyzer to send
  results per sample.
- **The specimen number.** The analyzer must send the LIMS specimen number, as printed on the
  label (`26-000123-1`). The example reads it from `O.3`. An analyzer that puts it elsewhere needs
  the matching path, for example `O.4.3`, with the source's `sample_id_path` set to the same path.
  The import matches the number to the specimens on the run.
- **Test codes.** The text written to the test column (`R.3.4`, the fourth component of the
  universal test ID) must match a line's name in the LIMS mapping. Either name the lines with the
  analyzer's codes, or translate the codes with a `lookup` table in the engine.
- **Values.** The engine copies values as text and does not convert them. Set the mapping's
  decimal mark to the one the analyzer uses. The import refuses a value with more decimal places
  than the line reports, as entry by hand does. The demonstration's chemistry profile, for
  example, reports glucose in whole numbers.
- **Units.** The import does not read the units column. The analyzer must report each test in the
  unit of its line in the LIMS, here mg/dL for glucose and g/dL for albumin. Otherwise convert the
  value in the engine, with a `calculate` rule, or change the analyzer's setting.
- **Other columns.** Units, flags and any other columns are written for people reading the file.
  The import reads only the specimen, test and result columns.

## The mapping in the LIMS

Under **Reference data**, open **Result file mappings** and save a mapping for the test:

| Field | Value for the example |
| --- | --- |
| Separator | Comma (,) |
| Decimal mark | Point (1.5) |
| Row naming the columns | 1 |
| Identifier column | `Specimen` |
| The identifier column holds | Specimen identifier |
| Layout | Long |
| Line column | `Test` |
| Value column | `Result` |
| Each line, such as Glucose (mg/dL) | The analyzer's code for it: `GLU` for glucose and `ALB` for albumin. Leave the other lines empty |

The engine writes one file for each message it delivers, which usually means one file for each
specimen. Import each file onto the run that holds the specimen. A row whose specimen is not on
that run is refused, and nothing is saved for it.

## What this leaves out

- Listening for ASTM, AU or HL7 v2 inside the LIMS, and collecting files from the folder.
- Control results: the import does not read control values from a file.
- Orders sent from the LIMS to the engine or to an analyzer.

Check each channel with your own analyzer and synthetic specimens before you use it for submitted
specimens. The laboratory decides how to verify an interface.

## Sources

The engine's behaviour described here is from OpenBGA Interface Engine `develop` at
`69f9b326111b7f161f30194b93ebc62c329faaba` (2026-12-16), read and run on 2026-12-19:
`docs/spec/configuration.md` §5.4 (folder write mode), §7.4 (delimited file settings and columns)
and §8.2 (mapping rules), `docs/spec/message-channels.md` §5.1 (writing files) and `crates/packie-files/src/codec.rs`
(the writer).
