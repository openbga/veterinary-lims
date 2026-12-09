"""Specimen labels as a PDF: one page per label, each page exactly the label size.

Labels are laid out by labels.layout and drawn with ReportLab, which needs no system library: the
codes as filled black rectangles (no image, so a printer prints every module edge sharp), the text
in the vendored font (labels.fonts), embedded as a subset. Each specimen's label is repeated for
the copies asked for, one after another, in the order given.

The output is the same bytes for the same labels: ReportLab's invariant mode fixes the creation
date and the document id, and nothing of the moment, the account or the host is written into the
file. The document's title names the accession only.

The PDF is drawn on request and not kept: the print record (labels.models.LabelPrint) and its audit
event say what was printed, by whom and when.
"""

import io

from reportlab.pdfgen import canvas

from . import fonts
from .layout import MM, LabelTooSmall, fit, plan

__all__ = ["LabelTooSmall", "laid_out", "pdf"]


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
    run_start = None
    # One rectangle per bar (a run of dark modules), so a wide bar has no seams.
    for index, value in enumerate(label_plan.bars + "0"):
        if value == "1" and run_start is None:
            run_start = index
        elif value != "1" and run_start is not None:
            page.rect(x + run_start * module, y, (index - run_start) * module, height, 0, 1)
            run_start = None
    module = label_plan.qr_module * MM
    left, top = label_plan.qr_x * MM, label_plan.qr_top * MM
    for row, values in enumerate(label_plan.qr):
        for column, value in enumerate(values):
            if value:
                page.rect(left + column * module, top - (row + 1) * module, module, module, 0, 1)


def _text(page, label_plan, text):
    regular, bold = fonts.register()
    x = label_plan.text_x * MM
    baseline = label_plan.text_top * MM - text.identifier_size * 0.93
    page.setFont(bold, text.identifier_size)
    page.drawString(x, baseline, text.identifier)
    baseline -= text.identifier_size * 0.25 + text.size * 1.0
    page.setFont(regular, text.size)
    for line in text.lines:
        page.drawString(x, baseline, line)
        baseline -= text.size * 1.18


def pdf(labels, stock, *, copies=1, title="Specimen labels"):
    """The PDF of `labels` (LabelContent, in order) on `stock`, `copies` pages of each; raises
    LabelTooSmall before drawing anything when one does not fit."""
    pages = laid_out(labels, stock)
    output = io.BytesIO()
    size = (float(stock.width) * MM, float(stock.height) * MM)
    page = canvas.Canvas(output, pagesize=size, invariant=1, pageCompression=1)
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
