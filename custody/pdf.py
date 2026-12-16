"""A private, on-demand copy of the verified custody history, independent of reports."""

import re
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate

from labels import fonts, pdf_settings
from labels.render import _fixed
from reports.models import MAX_PDF_BYTES
from reports.pdf import MARGIN, PAGE, _styles, markup

from .chain import local_time

FAILED = "The custody PDF could not be created. Contact a laboratory administrator."


class Unavailable(Exception):
    """A PDF that could not be safely drawn or exceeds the document size limit."""


def _story(case, chains, styles):
    def line(text, style="body"):
        # ReportLab collapses adjacent spaces. Keep all but the last in a run nonbreaking
        # so even a correction of a single space in the seal is visible in the document.
        return Paragraph(re.sub(r" (?= )", "&#160;", markup(text)), styles[style])

    accession = case.accession
    yield line(f"Custody record for {accession.number}", "title")
    yield line(f"Legal case marked by {case.marked_name} on {local_time(case.marked_at)}")
    yield line(f"Accession status: {accession.get_status_display()}")
    yield line(
        "Entries for each specimen are in signing order. Corrections keep the transfer number."
    )
    yield line("Each signature approves the entry and identifies the staff member who recorded it.")
    if not chains:
        yield line("No specimens recorded.")
    for chain in chains:
        code = chain.specimen.display_code
        yield line(f"Specimen {code}", "h2")
        if not chain.entries:
            yield line("No transfers recorded.")
        for entry in chain.entries:
            sig = entry.signature
            title = f"{code} · Entry {entry.number} · Transfer {entry.transfer}"
            if entry.corrects_id:
                title += f" · Corrects entry {entry.corrects.number}"
            if entry.paired_with:
                title += f" · Handover corrected with entry {entry.paired_with}"
            if entry.pk in chain.corrected:
                title += f" · Corrected by entry {chain.corrected[entry.pk]}"
            yield line(title, "h3")
            yield line(f"Transfer time: {local_time(entry.occurred_at)}")
            yield line(f"Handed over by: {entry.handed_by}")
            yield line(f"Handed to: {entry.handed_to}")
            yield line(f"Seal reference: {entry.seal}")
            if entry.reason:
                yield line(f"Reason for correction: {entry.reason}")
            yield line(
                f"Approved by {sig.signer_name} ({sig.signer_username}) · {sig.signer_roles}"
            )
            yield line(f"Signed: {local_time(sig.signed_at)} · Signature {sig.pk}")
            yield line(f"SHA-256: {sig.checksum}", "small")
    yield line(f"End of custody record for {accession.number}", "end")


def _canvas(number):
    """Put the accession and total page count on every sheet after pagination."""
    regular, bold = fonts.register()

    class CustodyCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _fixed(self)
            self.pages = []

        def showPage(self):
            self.pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self.pages)
            for index, state in enumerate(self.pages, 1):
                self.__dict__.update(state)
                self.setFont(bold, 9)
                self.drawString(MARGIN, PAGE[1] - MARGIN / 2, f"Custody record · {number}")
                self.setFont(regular, 8)
                self.drawString(MARGIN, MARGIN / 2, "Private laboratory record")
                self.drawRightString(PAGE[0] - MARGIN, MARGIN / 2, f"Page {index} of {total}")
                super().showPage()
            super().save()

    return CustodyCanvas


def render(case, chains):
    output = BytesIO()
    try:
        with pdf_settings.pinned():
            document = SimpleDocTemplate(
                output,
                pagesize=PAGE,
                leftMargin=MARGIN,
                rightMargin=MARGIN,
                topMargin=MARGIN,
                bottomMargin=MARGIN,
                title=f"Custody record for {case.accession.number}",
                author="",
                subject="",
                creator="OpenBGA Veterinary LIMS",
                invariant=1,
                pageCompression=1,
            )
            document.build(
                list(_story(case, chains, _styles())), canvasmaker=_canvas(case.accession.number)
            )
    except Exception:
        # A layout error may include the text it failed to draw. Do not log it.
        raise Unavailable from None
    data = output.getvalue()
    if not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
        raise Unavailable
    return data
