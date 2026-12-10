---
date: 2026-12-10
type: added
impact: high
title: Trace derived specimens and order tests on them
area: Accessions
link: accessions:list
---
Open a specimen and choose **Add derived specimen** to record an aliquot, tissue cassette, block,
slide, culture isolate or nucleic acid extract. Record its type and the date it was made. Each
derived specimen gets a permanent identifier under its parent. A slide made from block
`26-000123-1.2`, for example, could be `26-000123-1.2.1`.

The specimen page links to its ancestors and children. The accession groups each family together.
Receipt conditions and any deviation stay on the received specimen. Staff can order tests on each
derived specimen using its own type and the animal's species. Corrections require a reason.

Labels, result entry, turnaround lists and identifiers from other systems include derived
specimens; a derived specimen's results are judged for the animal on the day its received
specimen was collected. The Orders panel and the Specimen sort of the worklists use numeric
specimen identifiers, and labels print in that order. Specimens created by the demonstration
seed and preparations made from them carry a demonstration label.

## Technical notes

Run `manage.py migrate` before starting the updated application. Migration
`accessions.0030_derived_specimens` extends the specimen table. Existing specimens keep their
identifiers, decisions, orders and history. An existing demonstration gets the specimen labels
at its next reset. Reversal requires an empty accessions app and no
accession history. Report code can use
`accessions.specimen_selectors.specimens_with_lineage(accession)` for print order.
