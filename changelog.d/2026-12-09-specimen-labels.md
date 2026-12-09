---
date: 2026-12-09
type: added
impact: high
title: Specimen labels and scanning
area: Accessions
link: labels:scan
---
An accession's Specimens panel has Print labels. Client services, technologists, laboratory
supervisors and administrators tick the specimens (none is ticked when the page opens; Select all
ticks every one that takes a label) and the copies of each, and the labels open as a PDF, one label to a page at the laboratory's label size, ready for the label printer. Each label
carries the specimen identifier as text, as a Code 128 barcode and as a QR code, with the animal's
name and number and the specimen type; the codes hold the identifier only. Every print and reprint
is recorded with who, when, the specimens and the copies, and the page shows how many times each
specimen's labels were printed. This count also appears on the specimen and in the accession's Specimens panel. A rejected specimen, and the specimens of a cancelled accession,
take no label. A name the label font cannot draw as written prints the animal's number or the
type's code instead, and the page says so first.

Scan a specimen, under Accessioning, opens a specimen from its label: scan it with a scanner that
types like a keyboard, type the identifier and press Enter, or, where the browser can read codes,
use the phone's camera. Every staff role may scan. A laboratory supervisor sets the label size under
Setup; until then labels are 2 × 1 inches (50.8 × 25.4 mm). Both codes are drawn in whole dots of a
203 dpi printer, so a size is accepted only when, at that resolution, the codes fit an identifier of
the usual shape: the laboratory's prefix, the year, a six-digit sequence and a specimen place up to
99 (47.1 × 16.3 mm at least with no prefix, wider with a prefix). A longer identifier whose codes do
not fit is refused when printed, with "Choose a larger label size". Print and scan test labels on
the laboratory's own printer and scanners before using a size.

## Technical notes

Migrations `labels.0001_label_size_and_prints` and `labels.0002_label_database_rules` add the new
`labels` app's tables and triggers, and the label size row at the default size (revision 1, no
audit event; `reset_demo` makes it again after its erase): a print is never changed or deleted, each printed specimen must
belong to the print's accession and carry its identifier, and the label size row is never deleted.
A print holds the accession, its chosen specimens, their animals and types FOR SHARE while it
decides, draws and records, so a rejection, cancellation or rename committed first means no label,
and one committed later waits for it; a print's specimens are fixed in the database when it commits.
Unapplying either migration is refused while a saved label size, any other label record or its
recorded history exists; an empty database reverses cleanly. New dependencies: ReportLab (the PDF), segno (the QR code) and
python-barcode (the Code 128 symbol), all pure Python; the label font, DejaVu Sans Condensed, is
vendored in `labels/fonts`. The PDF is drawn on request and not stored, and the same labels give the
same bytes. The Scan page alone sends `Permissions-Policy: camera=(self)`; the content security
policy is unchanged. The demonstration seed prints labels for two accessions and one reprint, at the
default size.
