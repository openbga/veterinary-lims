---
date: 2026-12-19
type: added
impact: medium
title: Import analyser results that OpenBGA Interface Engine writes as files
area: Runs
link: imports:mappings
---
A new guide, `docs/interface-engine.md`, shows how to set up an Interface Engine channel so that an analyser's ASTM, AU or HL7 v2 results arrive as a file that the result file import reads. It lists the channel settings and the matching mapping. Staff import each file onto the run as usual.

## Technical notes

No migration or setting. `docs/examples/interface-engine/` holds the engine's simulator scenario and
the file the engine wrote from it. The import tests and a browser journey read that file. Keep the
channel's `require_single_group: true`: without it, the engine writes the first specimen's number
on every row of a batch upload.
