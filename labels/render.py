"""Specimen labels as a PDF: one page per label, each page exactly the label size.

Labels are laid out by labels.layout and drawn with ReportLab, which needs no system library: the
codes as filled black rectangles (no image, so a printer prints every module edge sharp), the text
in the vendored font (labels.fonts), embedded as a subset. Each specimen's label is repeated for
the copies asked for, one after another, in the order given.

The output is the same bytes for the same labels: ReportLab's invariant mode fixes the creation
date and the document id, and the date is set again to that fixed moment whatever the host says
(ReportLab would take SOURCE_DATE_EPOCH from the environment), so nothing of the moment, the
account or the host is written into the file. The document's title names the accession only.
Every ReportLab setting that changes the bytes written (how streams are encoded and compressed,
the invariant mode, comments, font subsetting and the like: PINNED) is set for each drawing,
whatever the host's ReportLab settings or RL_* environment variables say, and put back after it.

The text is drawn clipped to its own box, beside the QR code's quiet zone and above the barcode,
so no glyph (a mark that reaches out of its letter's box, say) can print inside either code's
quiet zone.

The PDF is drawn on request and not kept: the print record (labels.models.LabelPrint) and its audit
event say what was printed, by whom and when.
"""

import hashlib
import io
import threading
import time
from contextlib import contextmanager

from reportlab import rl_config
from reportlab.lib.utils import TimeStamp
from reportlab.pdfgen import canvas

from . import fonts
from .layout import DOT, GAP, MM, LabelTooSmall, fit, plan

__all__ = ["LabelTooSmall", "laid_out", "pdf"]


BAR_INSET = DOT / 2000  # millimetres, at each edge of a bar and of a QR module

# The moment ReportLab's invariant mode writes (2000-01-01 00:00 UTC).
INVARIANT_MOMENT = 946684800.0


class _Invariant(TimeStamp):
    """ReportLab's invariant time stamp, never taken from the environment."""

    def __init__(self):
        self.t = INVARIANT_MOMENT
        self.lt = time.gmtime(INVARIANT_MOMENT)
        self.YMDhms = tuple(self.lt)[:6]
        self.dhh = self.dmm = 0
        self.tzname = "UTC"


# ReportLab's settings read while a PDF is written that change its bytes, as this renderer pins
# them (ReportLab 5's defaults, with the invariant mode on). They are module-wide, so a drawing
# holds _PINNING while it sets and uses them.
PINNED = {
    "useA85": 1,  # streams ASCII85-encoded after compression
    "wrapA85": 0,
    "pageCompression": 1,
    "invariant": 1,
    "pdfComments": 0,
    "pdfMultiLine": 0,
    "documentLang": None,
    "defaultEncoding": "WinAnsiEncoding",
    "canvas_basefontname": "Helvetica",
    "canvas_baseColor": None,
    "allowTTFSubsetting": [],
    "ttfAsciiReadable": 1,
    "reserveTTFNotdef": 1,
    "autoGenerateMissingTTFName": 0,
    "shapeChecking": 1,
    "unShapedFontGlob": [],
}
_PINNING = threading.Lock()


@contextmanager
def _pinned():
    """ReportLab's byte-changing settings set to PINNED until the drawing ends."""
    with _PINNING:
        before = {name: getattr(rl_config, name) for name in PINNED}
        try:
            for name, value in PINNED.items():
                setattr(rl_config, name, list(value) if isinstance(value, list) else value)
            yield
        finally:
            for name, value in before.items():
                setattr(rl_config, name, value)


def _fixed(page):
    """Give the document the invariant moment and start its id from it, as ReportLab's
    invariant mode does when no SOURCE_DATE_EPOCH is set (pdfbase.pdfdoc.PDFDocument)."""
    document = page._doc
    document._timeStamp = _Invariant()
    document.signature = hashlib.md5(usedforsecurity=False)
    document.signature.update(b"a reportlab document")
    document.signature.update(ascii(INVARIANT_MOMENT).encode())


def laid_out(labels, stock):
    """[(LabelContent, Plan, Text)] of `labels` on `stock`; LabelTooSmall for the first label
    that does not fit."""
    result = []
    for label in labels:
        label_plan = plan(stock, label.code)
        result.append((label, label_plan, fit(label_plan, label.code, label.details)))
    return result


def _codes(page, label_plan):
    x, y, module = label_plan.bar_x * MM, label_plan.bar_y * MM, label_plan.bar_module * MM
    height = label_plan.bar_height * MM
    inset = BAR_INSET * MM
    run_start = None
    # One rectangle per bar (a run of dark modules), so a wide bar has no seams. Each edge of a bar
    # and of a QR module is moved in by BAR_INSET, a sliver of a dot: an edge exactly on a dot's
    # edge, written to the PDF's precision, could otherwise fall either side of it and print a
    # module a dot too wide.
    for index, value in enumerate(label_plan.bars + "0"):
        if value == "1" and run_start is None:
            run_start = index
        elif value != "1" and run_start is not None:
            left, width = x + run_start * module, (index - run_start) * module
            page.rect(left + inset, y, width - 2 * inset, height, 0, 1)
            run_start = None
    module = label_plan.qr_module * MM
    left, top = label_plan.qr_x * MM, label_plan.qr_top * MM
    for row, values in enumerate(label_plan.qr):
        for column, value in enumerate(values):
            if value:
                page.rect(
                    left + column * module + inset,
                    top - (row + 1) * module + inset,
                    module - 2 * inset,
                    module - 2 * inset,
                    0,
                    1,
                )


def _text(page, label_plan, text):
    regular, bold = fonts.register()
    page.saveState()
    # The text's box: from the edge of the QR code's quiet zone to the right edge, from the top of
    # the barcode to the top edge.
    box = page.beginPath()
    left = label_plan.text_x - GAP
    bottom = label_plan.bar_y + label_plan.bar_height
    box.rect(
        left * MM, bottom * MM, (label_plan.width - left) * MM, (label_plan.height - bottom) * MM
    )
    page.clipPath(box, stroke=0, fill=0)
    x = label_plan.text_x * MM
    baseline = label_plan.text_top * MM - text.identifier_size * 0.93
    page.setFont(bold, text.identifier_size)
    page.drawString(x, baseline, text.identifier)
    baseline -= text.identifier_size * 0.25 + text.size * 1.0
    page.setFont(regular, text.size)
    for line in text.lines:
        page.drawString(x, baseline, line)
        baseline -= text.size * 1.18
    page.restoreState()


def pdf(labels, stock, *, copies=1, title="Specimen labels"):
    """The PDF of `labels` (LabelContent, in order) on `stock`, `copies` pages of each; raises
    LabelTooSmall before drawing anything when one does not fit."""
    pages = laid_out(labels, stock)
    output = io.BytesIO()
    size = (float(stock.width) * MM, float(stock.height) * MM)
    with _pinned():
        page = canvas.Canvas(output, pagesize=size, invariant=1, pageCompression=1)
        _fixed(page)
        page.setTitle(title)
        page.setAuthor("")
        page.setSubject("")
        page.setCreator("OpenBGA Veterinary LIMS")
        for _label, label_plan, text in pages:
            for _copy in range(copies):
                page.setFillColorRGB(0, 0, 0)
                _codes(page, label_plan)
                _text(page, label_plan, text)
                page.showPage()
        page.save()
    return output.getvalue()
