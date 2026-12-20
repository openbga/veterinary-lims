"""Draw the original requisition once, with only its public request number in the QR."""

from io import BytesIO

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate

from accessions.days import laboratory_zone
from labels import fonts, pdf_settings
from labels.layout import qr_matrix
from reports.pdf import markup

from .choices import label


def render(submission):
    snapshot = submission.declaration
    output = BytesIO()
    code = submission.number
    matrix = qr_matrix(code)

    def frame(page, document):
        page.saveState()
        page.setFont(fonts.BOLD, 16)
        page.drawString(50, 727, f"Requisition   {code}")
        page.setFont(fonts.REGULAR, 9)
        page.drawString(50, 708, "As submitted by the client. Receipt is recorded separately.")
        # Leave at least four modules of clear space around every side of the symbol.
        pitch = 76 / (len(matrix) + 8)
        for y, cells in enumerate(matrix):
            for x, dark in enumerate(cells):
                if dark:
                    page.rect(
                        485 + (x + 4) * pitch, 766 - (y + 5) * pitch, pitch, pitch, stroke=0, fill=1
                    )
        page.drawString(50, 32, f"{code}     Page {document.page}")
        page.restoreState()

    with pdf_settings.pinned():
        regular, bold = fonts.register()
        document = SimpleDocTemplate(
            output,
            title=f"Requisition {code}",
            creator="OpenBGA Veterinary LIMS",
            author="",
            pagesize=letter,
            leftMargin=44,
            rightMargin=44,
            topMargin=105,
            bottomMargin=48,
            invariant=1,
            pageCompression=1,
        )
        normal = ParagraphStyle("Text", fontName=regular, fontSize=10, leading=14, spaceAfter=4)
        heading = ParagraphStyle(
            "Title",
            parent=normal,
            fontName=bold,
            fontSize=12,
            spaceBefore=10,
            leading=16,
            keepWithNext=True,
        )
        story = []

        def line(text, style=normal):
            story.append(Paragraph(markup(text), style))

        line(snapshot["laboratory"], heading)
        line(submission.organization)
        if submission.site_name:
            line(f"Site   {submission.site_name}")
        moment = submission.submitted_at.astimezone(laboratory_zone())
        line(f"Submitted   {moment:%Y-%m-%d %H:%M %Z}   by {submission.sender}")
        line(f"Collection date   {snapshot['collected_on']}")
        if submission.reference:
            line(f"Reference   {submission.reference}")
        for animal in snapshot["animals"]:
            title = f"Animal {animal['key'][1:]}   {animal['name']}   {label(animal['species'])}"
            line(title, heading)
            if animal["identifier"]:
                line(f"{animal['scheme_label']}   {animal['identifier']}")
            for specimen in animal["specimens"]:
                position = f"Animal {animal['key'][1:]} · Specimen {specimen['key'][1:]}"
                line(
                    f"{position}   {label(specimen['type'])}   "
                    f"Containers   {specimen['containers']}"
                )
                for choice in specimen["requested"]:
                    line(
                        f"{position} · {choice['kind'].title()}   {label(choice)}   "
                        f"v{choice['version']}"
                    )
                    for member in choice.get("members", []):
                        line(
                            f"{position} · {choice['code']} · {label(member)}   "
                            f"v{member['version']}"
                        )
        line(f"End of request   {code}")
        document.build(story, onFirstPage=frame, onLaterPages=frame)
    if output.tell() > 20 * 1024 * 1024:
        raise ValidationError(
            gettext_noop("The requisition is too large. Split it into smaller requests.")
        )
    return output.getvalue()
