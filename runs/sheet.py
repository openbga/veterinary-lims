"""The run sheet: the run's current positions, to set up the instrument, as CSV and as a PDF.

Each row is one position in order: its number, its well on a plate, and the order (accession,
specimen, its type, the animal or group and species, priority) or the control. The PDF prints
the run's details above the same rows and, for a plate, the plate as a grid of wells. Both are
drawn on request and not kept; the download is an access record of the run (core.access).
"""

import csv
import io
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from billing.invoice_csv import _spreadsheet_cell
from labels import fonts, pdf_settings
from labels.render import _fixed
from reports.models import MAX_PDF_BYTES
from reports.pdf import MARGIN, PAGE, _styles, markup

from .models import Layout

COLUMNS = (
    "run",
    "test_code",
    "set_up_on",
    "instrument",
    "operator",
    "position",
    "well",
    "kind",
    "accession",
    "specimen",
    "specimen_type",
    "subject",
    "species",
    "priority",
    "control",
)


class Unavailable(Exception):
    """A run sheet PDF that could not be drawn or is too large."""


def operator_name(run):
    return run.operator.get_full_name() or run.operator.get_username()


def _row(place):
    order = place.order
    if order is None:
        return ("control", "", "", "", "", "", "", place.control)
    subject = order.specimen.subject
    return (
        "order",
        order.accession.number,
        order.specimen.display_code,
        order.specimen.specimen_type.name,
        subject.label or "",
        subject.species_name or "",
        "STAT" if order.is_stat else "Routine",
        "",
    )


def rows(run, places):
    head = (
        run.number,
        run.test.code,
        run.set_up_on.isoformat(),
        run.instrument,
        operator_name(run),
    )
    for place in places:
        yield (*head, place.number, place.well, *_row(place))


def csv_bytes(run, places):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in rows(run, places):
        writer.writerow(map(_spreadsheet_cell, row))
    return output.getvalue().encode("utf-8-sig")


def _cell(place, style, compact):
    if place is None:
        return ""
    if compact:
        # A 384-well plate leaves no room for codes; the positions below name each one.
        return str(place.number)
    if place.order is None:
        return Paragraph(markup(place.control), style)
    order = place.order
    return Paragraph(
        f"{markup(order.specimen.display_code)}<br/>{markup(order.accession.number)}", style
    )


def _story(run, places, plate, styles):
    yield Paragraph(markup(f"Run sheet {run.number}"), styles["title"])
    details = (
        f"Test: {run.test.name} ({run.test.code}) · Set-up day: {run.set_up_on.isoformat()} · "
        f"Instrument: {run.instrument} · Operator: {operator_name(run)} · "
        f"Layout: {Layout(run.layout).label}"
    )
    yield Paragraph(markup(details), styles["body"])
    grid_style = TableStyle(
        [
            ("FONTNAME", (0, 0), (-1, -1), styles["small"].fontName),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
        ]
    )
    if plate:
        yield Spacer(0, 8)
        yield Paragraph("Plate", styles["h2"])
        small = styles["small"]
        header = ["", *(str(n) for n in range(1, len(plate[0][1]) + 1))]
        compact = len(header) > 13
        body = [
            [letter, *(_cell(place, small, compact) for place in cells)] for letter, cells in plate
        ]
        width = (PAGE[1] - 2 * MARGIN - 18) / (len(header) - 1)
        table = Table([header, *body], colWidths=[18] + [width] * (len(header) - 1), repeatRows=1)
        table.setStyle(grid_style)
        yield table
    yield Spacer(0, 8)
    yield Paragraph("Positions", styles["h2"])
    if not places:
        yield Paragraph("No orders or controls are on this run.", styles["body"])
        return
    small = styles["small"]
    header = [
        "Position",
        "Well",
        "Accession",
        "Specimen",
        "Type",
        "Animal or group",
        "Species",
        "Priority",
        "Control",
    ]
    body = []
    for place in places:
        kind, *cells = _row(place)
        body.append(
            [str(place.number), place.well, *(Paragraph(markup(cell), small) for cell in cells)]
        )
    table = Table([header, *body], repeatRows=1)
    table.setStyle(grid_style)
    yield table
    yield Spacer(0, 8)
    yield Paragraph(markup(f"End of run sheet {run.number}"), styles["small"])


def _canvas(number):
    regular, _ = fonts.register()

    class SheetCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _fixed(self)
            self.pages = []

        def showPage(self):
            self.pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self.pages)
            width, _ = landscape(PAGE)
            for index, state in enumerate(self.pages, 1):
                self.__dict__.update(state)
                self.setFont(regular, 8)
                self.drawString(MARGIN, MARGIN / 2, f"Run sheet · {number}")
                self.drawRightString(width - MARGIN, MARGIN / 2, f"Page {index} of {total}")
                super().showPage()
            super().save()

    return SheetCanvas


def pdf_bytes(run, places, plate):
    output = BytesIO()
    try:
        with pdf_settings.pinned():
            document = SimpleDocTemplate(
                output,
                pagesize=landscape(PAGE),
                leftMargin=MARGIN,
                rightMargin=MARGIN,
                topMargin=MARGIN,
                bottomMargin=MARGIN,
                title=f"Run sheet {run.number}",
                author="",
                subject="",
                creator="OpenBGA Veterinary LIMS",
                invariant=1,
                pageCompression=1,
            )
            document.build(
                list(_story(run, places, plate, _styles())), canvasmaker=_canvas(run.number)
            )
    except Exception:
        # A layout error may include the text it failed to draw. Do not log it.
        raise Unavailable from None
    data = output.getvalue()
    if not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
        raise Unavailable
    return data
