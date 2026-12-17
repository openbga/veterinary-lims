"""Render only the frozen billing fields. Never look up a current name or price."""

import io
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer

from labels import fonts, pdf_settings
from labels.render import _fixed
from reports.pdf import markup


def render(document, lines):
    output = io.BytesIO()
    title = f"{document.get_kind_display()} {document.code}"
    with pdf_settings.pinned():
        regular, bold = fonts.register()
        pdf = SimpleDocTemplate(
            output,
            pagesize=letter,
            topMargin=48,
            bottomMargin=48,
            leftMargin=42,
            rightMargin=42,
            title=title,
            author="",
            creator="OpenBGA Veterinary LIMS",
            invariant=1,
            pageCompression=1,
        )
        body = ParagraphStyle("Body", fontName=regular, fontSize=9, leading=12)
        heading = ParagraphStyle("Heading", parent=body, fontName=bold, fontSize=14, leading=18)
        small = ParagraphStyle("Small", parent=body, fontSize=8, leading=10)
        label = ParagraphStyle("Label", parent=body, fontName=bold, spaceBefore=8, spaceAfter=3)
        amount = ParagraphStyle("Amount", parent=body, alignment=TA_RIGHT)
        total = ParagraphStyle("Total", parent=heading, alignment=TA_RIGHT, spaceBefore=12)
        issued = document.issued_at.astimezone(ZoneInfo(document.zone))

        def text(value, style=body):
            return Paragraph(markup(value), style)

        story = [
            text(document.laboratory_name, heading),
            *(text(part) for part in document.laboratory_address),
            text(" · ".join(filter(None, (document.laboratory_phone, document.laboratory_email)))),
            Spacer(1, 12),
            text(title, heading),
            text(
                f"Issued {issued.isoformat(sep=' ', timespec='seconds')} "
                f"by {document.issued_by_name}"
            ),
            text(f"Ready from {document.ready_from} through {document.ready_to}"),
            text("Bill to", label),
            text(document.payer_name),
            *(text(part) for part in document.payer_address),
        ]
        if document.payer_account:
            story.append(text(f"Account {document.payer_account}"))
        if document.is_credit:
            story.extend(
                [
                    text(f"Credit against {document.original.code}", label),
                    text(f"Reason for credit — {document.reason}"),
                ]
            )
        story.append(Spacer(1, 12))
        rows = [
            [
                text(name, label)
                for name in ("Line", "Accession", "Item", "Charged", "Ready", document.currency)
            ]
        ]
        for line in lines:
            source = f"Charge {line.charge_id} · {line.get_kind_display()}"
            if line.original_id:
                source += f" · Invoice line {line.original.position}"
            rows.append(
                [
                    text(str(line.position)),
                    text(line.accession_number),
                    [text(line.description), text(source, small)],
                    text(str(line.charged_on)),
                    text(str(line.ready_on)),
                    text(f"{line.amount:.2f}", amount),
                ]
            )
        story.append(
            LongTable(
                rows,
                colWidths=[40, 76, 182, 64, 64, 90],
                repeatRows=1,
                hAlign="LEFT",
                splitInRow=1,
                style=[
                    ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ],
            )
        )
        story.append(
            KeepTogether(
                [
                    text(f"Total   {document.currency} {document.total:.2f}", total),
                    text(f"End of {document.get_kind_display().lower()} {document.code}", label),
                ]
            )
        )

        def footer(canvas, doc):
            if doc.page == 1:
                _fixed(canvas)
            canvas.saveState()
            canvas.setFont(bold, 8)
            canvas.drawString(45, 26, title)
            canvas.drawRightString(letter[0] - 45, 26, f"Page {doc.page}")
            canvas.restoreState()

        pdf.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
