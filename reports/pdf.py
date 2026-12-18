"""A report version's PDF, made from its frozen copy alone.

render(content, release) lays out the copy (reports.content) and the release's details (its
number, kind, time, who released it and the versions it replaces) on US Letter pages with
ReportLab, without external fetches. Images come from the frozen copy.
The text is drawn in the vendored DejaVu Sans Condensed (labels.fonts), embedded as a
subset. A character the font cannot draw as written (labels.fonts.drawable: a right-to-left
script, a script the font lacks, an invisible formatting character) is printed as its code point
(`[U+4E2D]`), never as an empty box or as nothing, and the frozen copy keeps it as written.

Every page carries the laboratory's name, the report number and whether the version is
preliminary or final at its head, and the report number with "Page n of N" at its foot; the last
line is "End of report" with the report number. What the page prints, in order: the laboratory's
name and address; the version (preliminary or final, its number, when and by whom it was
released, and the versions it replaces); the accession; the submitter and the owner; the
collection premises with its premises identification number and location identifier; the animals
with their species, breed, sex and age at collection; the specimens with their collection and
receipt dates and receipt decisions, a derived one under its parent with what it was made from;
the rejected specimens with their reasons; the deviation statements; each specimen's tests (a
derived specimen's under its identifier with its received specimen's deviation statement, each
test with the panel it was ordered from): a reviewed one with each line's value, unit, reference
interval, flag and note, its comment and who reviewed it and when, a pending one named as
pending, a cancelled one named as cancelled; and the tests still pending, for a preliminary
version. A value, an interval or a flag from the demonstration seed is marked as such.

The output is the same bytes for the same copy and release: ReportLab's invariant mode with its
settings pinned (labels.pdf_settings, labels.render's fixed moment), so nothing of the moment it
was drawn, the account or the host is written into the file.
"""

import base64
import hashlib
import io
import unicodedata
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from catalog.official_forms import keep_spaces
from labels import fonts, pdf_settings
from labels.render import _fixed

from .bulk import by_animal
from .display import (
    KIND_TITLES,
    NUMBERS_DEMO,
    VALUE_DEMO,
    earlier_values,
    made_from,
    moment,
    panel_of,
    pending_summary,
    received_deviation,
    replaces_text,
    specimen_subject,
    subjects_by_place,
    tests_in,
)
from .models import MAX_PDF_BYTES, Kind

PAGE = letter
MARGIN = 0.75 * inch
STATE_TEXT = {"pending": "Pending: not reviewed yet", "cancelled": "Cancelled: not tested"}


class ReportTooLarge(Exception):
    """The PDF would be larger than the database keeps (models.MAX_PDF_BYTES)."""


# --- Text ---------------------------------------------------------------------------------------


def printable(text):
    """`text` as the PDF draws it: NFC-composed, each character the font cannot draw as written
    replaced by its code point in brackets."""
    drawn = []
    previous = ""
    for character in fonts.composed(str(text or "")):
        if character == "\n":
            drawn.append(character)
            previous = ""
            continue
        if character == "\t":
            character = " "
        if fonts.drawable(previous + character):
            drawn.append(character)
            previous = character if not unicodedata.combining(character) else previous
        else:
            drawn.append(f"[U+{ord(character):04X}]")
            previous = ""
    return "".join(drawn)


def markup(text):
    """`text` as Paragraph markup: printable, escaped, its line breaks kept."""
    return escape(printable(text)).replace("\n", "<br/>")


def fitted(text, face, size, room):
    """`text` cut to fit `room` points at `size` in `face`, ending with an ellipsis when cut."""
    if fonts.width(text, face, size) <= room:
        return text
    while text and fonts.width(text + "…", face, size) > room:
        text = text[:-1]
    return text + "…"


# --- Styles -------------------------------------------------------------------------------------


def _styles():
    regular, bold = fonts.register()
    registerFontFamily(regular, normal=regular, bold=bold, italic=regular, boldItalic=bold)
    base = ParagraphStyle("body", fontName=regular, fontSize=9, leading=11.5)
    return {
        "body": base,
        "small": ParagraphStyle("small", parent=base, fontSize=8, leading=10, spaceBefore=2),
        "lab": ParagraphStyle("lab", parent=base, fontName=bold, fontSize=14, leading=17),
        "title": ParagraphStyle("title", parent=base, fontName=bold, fontSize=13, leading=16),
        "h2": ParagraphStyle(
            "h2",
            parent=base,
            fontName=bold,
            fontSize=10.5,
            leading=13,
            spaceBefore=9,
            spaceAfter=3,
            keepWithNext=1,
        ),
        "h3": ParagraphStyle(
            "h3",
            parent=base,
            fontName=bold,
            fontSize=9.5,
            leading=12,
            spaceBefore=6,
            spaceAfter=2,
            keepWithNext=1,
        ),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=10.5),
        "head": ParagraphStyle("head", parent=base, fontName=bold, fontSize=8.5, leading=10.5),
        "end": ParagraphStyle(
            "end", parent=base, fontName=bold, fontSize=10, leading=13, spaceBefore=14
        ),
    }


def _animal_sections(data, width):
    """Keep identifiers with their results, including every part of a very long row."""
    # Reserve space for the frame, section heading, repeated header and cell padding.
    room = PAGE[1] - 2 * MARGIN - inch
    sections = [data[0]]
    for reference, animal, specimen, readings in data[1:]:
        label = reference
        while readings.wrap(width, room)[1] > room:
            first, readings = readings.split(width, room)
            sections.append([label, animal, specimen, first])
            label = Paragraph(f"{reference.text}<br/>(continued)", reference.style)
        sections.append([label, animal, specimen, readings])
    return sections


def _table(rows, widths, styles, *, header=True, animal_results=False, caption=None):
    """A table of text cells: the first row a header repeated on every page it runs onto."""
    data = [
        [
            Paragraph(markup(cell), styles["head" if header and index == 0 else "cell"])
            for cell in row
        ]
        for index, row in enumerate(rows)
    ]
    # Ordinary rows can continue within a cell. Animal rows break only between
    # identified sections so that a page never opens with unattributed values.
    padding = 3
    if animal_results:
        data = _animal_sections(data, widths[-1] - 2 * padding)
    # A roster can span many sheets. Keep its full external identifier and the
    # column names with every member, and never separate a member across sheets.
    if caption:
        data.insert(0, [Paragraph(markup(caption), styles["head"]), *([""] * (len(widths) - 1))])
    headings = int(header) + int(bool(caption))
    table = Table(
        data,
        colWidths=widths,
        repeatRows=headings,
        hAlign="LEFT",
        splitInRow=0 if animal_results or caption else 1,
    )
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), padding),
        ("RIGHTPADDING", (0, 0), (-1, -1), padding),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.grey),
    ]
    if caption:
        commands.extend(
            [
                ("SPAN", (0, 0), (-1, 0)),
                ("TOPPADDING", (0, 0), (-1, 0), 7),
            ]
        )
    if header:
        commands.append(("LINEBELOW", (0, headings - 1), (-1, headings - 1), 0.75, colors.black))
    table.setStyle(TableStyle(commands))
    return table


def _facts(pairs, styles, width):
    """Label and value pairs, two columns, leaving out those with no value."""
    rows = [(label, value) for label, value in pairs if value]
    if not rows:
        return Spacer(0, 0)
    return _table(rows, [width * 0.28, width * 0.72], styles, header=False)


# --- The document -------------------------------------------------------------------------------


def _story(content, release, styles, width):
    story = []
    lab = content["laboratory"]
    accession = content["accession"]
    story.append(Paragraph(markup(lab["name"]), styles["lab"]))
    for line in lab["address"]:
        story.append(Paragraph(markup(line), styles["body"]))
    contact = " · ".join(part for part in (lab.get("phone"), lab.get("email")) if part)
    if contact:
        story.append(Paragraph(markup(contact), styles["body"]))
    story.append(Spacer(0, 8))
    if amendment := content.get("amendment"):
        story.append(Paragraph(markup(f"Amendment to report {amendment['base']}"), styles["title"]))
        story.append(Paragraph(markup(f"Reason: {amendment['reason']}"), styles["body"]))
        story.append(Paragraph("What changed", styles["h2"]))
        for item in amendment["changes"]:
            story.append(Paragraph(markup(item), styles["body"]))
        story.append(Spacer(0, 8))
    story.append(
        Paragraph(markup(f"{KIND_TITLES[release['kind']]} {release['code']}"), styles["title"])
    )
    story.append(
        Paragraph(
            markup(
                replaces_text(
                    release["kind"], release.get("replaces") or [], release.get("replaced_kinds")
                )
            ),
            styles["body"],
        )
    )
    pending = tests_in(content, "pending")
    reviewed = tests_in(content, "reviewed")
    if release["kind"] == Kind.PRELIMINARY and (summary := pending_summary(content)):
        story.append(Paragraph(markup(summary), styles["body"]))
    story.append(Spacer(0, 4))
    story.append(
        _facts(
            [
                ("Report number", release["code"]),
                ("Version", f"{release['number']} ({KIND_TITLES[release['kind']].lower()})"),
                ("Released", moment(release["released_at"])),
                ("Released by", release["released_by"]),
                ("Replaces", ", ".join(release.get("replaces") or []) or "Nothing"),
            ],
            styles,
            width,
        )
    )

    story.append(Paragraph("Accession", styles["h2"]))
    submitter = content["submitter"]
    veterinarian = submitter["veterinarian"]
    if veterinarian and submitter.get("licence"):
        veterinarian = f"{veterinarian} (licence or accreditation {submitter['licence']})"
    story.append(
        _facts(
            [
                ("Accession number", accession["number"]),
                ("Client's reference", accession["client_reference"]),
                ("Submitter", submitter["organization"]),
                ("Submitting site", submitter["site"]),
                ("Submitting veterinarian", veterinarian),
                ("Owner", content["owner"]),
                ("Purpose of testing", accession["purpose"]),
                ("Priority", accession["priority"]),
                ("Collected", accession["collected_on"]),
                ("Received", moment(accession["received_at"])),
            ],
            styles,
            width,
        )
    )

    premises = content.get("premises")
    if premises:
        story.append(Paragraph("Collection premises", styles["h2"]))
        mark = f" ({NUMBERS_DEMO})" if premises["demonstration"] else ""
        story.append(
            _facts(
                [
                    ("Premises", premises["site_name"]),
                    (
                        "Premises identification number",
                        f"{premises['premises_number']}{mark}"
                        if premises["premises_number"]
                        else "",
                    ),
                    (
                        "Location identifier",
                        f"{premises['location_identifier']}{mark}"
                        if premises["location_identifier"]
                        else "",
                    ),
                ],
                styles,
                width,
            )
        )

    subjects = subjects_by_place(content)
    if content["animals"]:
        story.append(Paragraph("Animals", styles["h2"]))
        story.append(
            _table(
                [("#", "Animal", "Name", "Species", "Breed", "Sex", "Age at collection")]
                + [
                    (
                        str(animal["place"]),
                        animal["number"],
                        animal["name"],
                        animal["species"],
                        animal["breed"] or "Not given",
                        animal["sex"],
                        animal["age"] or "Not known",
                    )
                    for animal in content["animals"]
                ],
                [w * width for w in (0.05, 0.14, 0.16, 0.16, 0.19, 0.14, 0.16)],
                styles,
            )
        )

    for group in content.get("groups", []):
        story.append(Paragraph("Group at collection", styles["h2"]))
        story.append(
            _facts(
                [
                    ("Group number", group["number"]),
                    ("Name", group["name"]),
                    ("Kind", group["kind"]),
                    ("Species", group["species"]),
                    ("Production class", group["production_class"] or "Not given"),
                    ("Number in group", group["total"] or "Unknown"),
                    ("Number affected", group["affected"] or "Unknown"),
                    ("Number dead", group["dead"] or "Unknown"),
                ],
                styles,
                width,
            )
        )

    for pool in content.get("pools", []):
        story.append(
            _table(
                [("Member specimen", "Animal number", "Reference at receipt")]
                + [
                    (
                        member["specimen"],
                        member["number"],
                        ("Tube " if member.get("tube") else "") + member.get("reference", "—"),
                    )
                    for member in pool["members"]
                ],
                [width * 0.36, width * 0.30, width * 0.34],
                styles,
                caption=(
                    f"Pool {pool['number']} · {pool['species']} · Membership {pool['revision']}"
                ),
            )
        )

    story.append(Paragraph("Specimens", styles["h2"]))
    story.append(
        _table(
            [
                (
                    "Specimen",
                    "Subject"
                    if content.get("pools")
                    else ("Animal or group" if content.get("groups") else "Animal"),
                    "Type",
                    "Collected",
                    "Received",
                    "Decision on receipt",
                )
            ]
            + [
                (
                    specimen["code"],
                    specimen_subject(subjects, specimen),
                    specimen["type"],
                    specimen["collected_on"],
                    moment(specimen["received_at"]),
                    made_from(specimen) or specimen["decision_label"],
                )
                for specimen in content["specimens"]
            ],
            [w * width for w in (0.17, 0.17, 0.18, 0.12, 0.18, 0.18)],
            styles,
        )
    )
    rejected = [s for s in content["specimens"] if s["decision"] == "rejected"]
    if rejected:
        story.append(Paragraph("Rejected specimens: not tested", styles["h2"]))
        story.append(
            _table(
                [("Specimen", "Reason")]
                + [(specimen["code"], specimen["rejection_reason"]) for specimen in rejected],
                [width * 0.25, width * 0.75],
                styles,
            )
        )
    deviations = [s for s in content["specimens"] if s["statement"]]
    if deviations:
        story.append(Paragraph("Deviations on receipt", styles["h2"]))
        story.append(
            _table(
                [("Specimen", "Statement: the results it may affect")]
                + [(specimen["code"], specimen["statement"]) for specimen in deviations],
                [width * 0.25, width * 0.75],
                styles,
            )
        )

    animal_rows, details = by_animal(content)
    if animal_rows:
        story.append(Paragraph("Results by animal", styles["h2"]))
        story.append(
            _table(
                [("Reference", "Animal", "Original specimen", "Results and review"), *animal_rows],
                [w * width for w in (0.15, 0.18, 0.17, 0.50)],
                styles,
                animal_results=True,
            )
        )
    if not animal_rows or any(s["tests"] for s in details):
        story.append(Paragraph("Results", styles["h2"]))
    if not any(specimen["tests"] for specimen in content["specimens"]):
        story.append(Paragraph("No tests were ordered.", styles["body"]))
    for specimen in details:
        if not specimen["tests"]:
            continue
        animal = specimen_subject(subjects, specimen)
        heading = f"Specimen {specimen['code']} · {specimen['type']} · {animal}"
        if specimen.get("derived"):
            heading = f"{heading} · {specimen['derived']} of {specimen['parent']}"
        story.append(Paragraph(markup(heading), styles["h3"]))
        if specimen.get("received_statement"):
            story.append(Paragraph(markup(received_deviation(specimen)), styles["body"]))
        for test in specimen["tests"]:
            story.extend(_test(test, styles, width))

    if release["kind"] == Kind.PRELIMINARY and pending:
        story.append(Paragraph("Tests pending", styles["h2"]))
        story.append(
            _table(
                [("Specimen", "Test")]
                + [(code, f"{test['name']} ({test['code']})") for code, test in pending],
                [width * 0.25, width * 0.75],
                styles,
            )
        )
    story.append(Spacer(0, 6))
    story.append(
        Paragraph(
            markup(
                f"Tests reported as reviewed: {len(reviewed)}. Tests pending: {len(pending)}. "
                f"Tests cancelled: {len(tests_in(content, 'cancelled'))}."
            ),
            styles["small"],
        )
    )
    story.append(
        Paragraph(
            markup(f"Released by {release['released_by']} on {moment(release['released_at'])}."),
            styles["body"],
        )
    )
    story.append(Paragraph(markup(f"End of report {release['code']}"), styles["end"]))
    return story


class _ReportPicture(Flowable):
    """Expose an in-memory JPEG with an unambiguous ReportLab resource name.

    Canvas keys an ImageReader by decoded pixels alone. The same byte sequence
    can depict different pictures at different widths. For a JPEG source with
    jpeg_fh(), the canvas uses str(source) and embeds the JPEG unchanged.
    """

    def __init__(self, picture, available):
        super().__init__()
        self.jpeg = base64.b64decode(picture["jpeg"], validate=True)
        digest = hashlib.sha256(self.jpeg).hexdigest()
        if digest != picture["sha256"]:
            raise ValueError("An image checksum differs from the approved copy.")
        w, h = picture["width"], picture["height"]
        self.name = f"report-image-{w}x{h}-{digest}"
        self.hAlign = "LEFT"
        scale = min(available / w, 3.75 * inch / h, 1)
        self.width, self.height = w * scale, h * scale

    def __str__(self):
        return self.name

    def jpeg_fh(self):
        return io.BytesIO(self.jpeg)

    def draw(self):
        self.canv.drawImage(self, 0, 0, self.width, self.height)


def _susceptibility(line, table, styles, width):
    """A susceptibility line: its isolate and identification, then a row per drug."""
    organism = table["organism"] or "no identification"
    demo = f" ({VALUE_DEMO})" if line.get("demo") else ""
    head = f"{line['name']} ({line['code']}) · Isolate {table['isolate']}, {organism}{demo}"
    rows = [
        (row["drug"], row["value"], row["interpretation"], row["breakpoint"] or row["note"])
        for row in table["rows"]
    ]
    header = ("Drug", f"{table['measure']} ({table['unit']})", "Interpretation", "Breakpoint used")
    widths = [w * width for w in (0.24, 0.14, 0.2, 0.42)]
    return [
        Paragraph(markup(head), styles["body"]),
        _table([header, *rows], widths, styles),
    ]


def _test(test, styles, width):
    title = [Paragraph(markup(f"{test['name']} ({test['code']})"), styles["h3"])]
    if form := test.get("official_form"):
        label = (
            f"Official form {form['number']} · edition {form['edition']} · serial {form['serial']}"
        )
        title.append(Paragraph(keep_spaces(markup(label)), styles["small"]))
    if test.get("panel"):
        title.append(Paragraph(markup(panel_of(test)), styles["small"]))
    if test["state"] != "reviewed":
        state = Paragraph(markup(STATE_TEXT[test["state"]]), styles["body"])
        return [KeepTogether([*title, state])]
    if laboratory := test.get("performing_laboratory"):
        title.append(Paragraph(markup(f"Performed by {laboratory}"), styles["body"]))
    parts = list(title)
    header = ("Line", "Result", "Unit", "Reference interval", "Flag")
    rows = []
    widths = [w * width for w in (0.27, 0.27, 0.11, 0.23, 0.12)]
    notes = []
    for line in test["lines"]:
        value = line["value"]
        if line.get("demo"):
            value = f"{value} ({VALUE_DEMO})"
        if table := line.get("susceptibility"):
            if rows:
                parts.append(_table([header, *rows], widths, styles))
                rows.clear()
            parts.extend(_susceptibility(line, table, styles, width))
            continue
        if line.get("narrative") or test.get("case"):
            if rows:
                parts.append(_table([header, *rows], widths, styles))
                rows.clear()
            if case := test.get("case"):
                recorded = moment(case["first_recorded_at"])
                parts.append(
                    Paragraph(
                        markup(f"Gross findings · First recorded {recorded}"), styles["small"]
                    )
                )
            parts.append(Paragraph(markup(f"{line['name']} ({line['code']})"), styles["h3"]))
            parts.append(Paragraph(markup(value), styles["body"]))
            continue
        rows.append(
            (
                f"{line['name']} ({line['code']})",
                value,
                line.get("unit", ""),
                line.get("interval", ""),
                line.get("flag", ""),
            )
        )
        if line.get("note"):
            notes.append(f"{line['name']}: {line['note']}")
    if rows:
        parts.append(_table([header, *rows], widths, styles))
    for note in notes:
        parts.append(Paragraph(markup(note), styles["small"]))
    if test.get("comment"):
        parts.append(Paragraph(markup(f"Comment: {test['comment']}"), styles["body"]))
    for picture in test.get("images", ()):
        image = _ReportPicture(picture, width)
        caption = Paragraph(markup(picture["caption"]), styles["body"])
        parts.append(KeepTogether([Spacer(0, 6), image, caption]))
    by = "Signed out by pathologist" if test.get("signed_out") else "Reviewed by"
    parts.append(
        Paragraph(
            markup(f"{by} {test['reviewed_by']} on {moment(test['reviewed_at'])}."),
            styles["small"],
        )
    )
    if case := test.get("case"):
        if summary := case["summary"]:
            parts.append(Paragraph("Case summary", styles["h3"]))
            parts.append(Paragraph(markup(summary["text"]), styles["body"]))
            attribution = (
                f"Signed by pathologist {summary['signed_by']} on {moment(summary['signed_at'])}."
            )
            parts.append(Paragraph(markup(attribution), styles["small"]))
        else:
            parts.append(Paragraph("Case summary pending pathologist sign-out.", styles["body"]))
    held = len(title) + 1  # the title, the panel it came from and the table, kept together
    if previous := earlier_values(test):
        parts.append(Paragraph("Earlier results", styles["h3"]))
        rows = [("Line", "Collected", "Earlier result", "Specimen", "Source report")]
        for source in previous:
            result = " ".join(filter(None, (source["value"], source["unit"])))
            if source["demo"]:
                result += f" ({VALUE_DEMO})"
            if source["statement"]:
                result += f"\nDeviation on receipt: {source['statement']}"
            rows.append(
                (
                    source["line"],
                    source["collected_on"],
                    result,
                    source["specimen"],
                    f"{source['report']}\n{source['kind']} · {source['released_on']}",
                )
            )
        parts.append(_table(rows, [w * width for w in (0.14, 0.14, 0.28, 0.20, 0.24)], styles))
    return [KeepTogether(parts[:held]), *parts[held:]]


def _page_canvas(content, release):
    """The canvas class for one report: each page drawn once the number of pages is known, with
    the report's head and foot."""
    regular, bold = fonts.register()
    head_left = printable(content["laboratory"]["name"]).replace("\n", " ")
    head_right = printable(f"{KIND_TITLES[release['kind']]} {release['code']}")
    foot = printable(f"Report {release['code']}")
    room = PAGE[0] - 2 * MARGIN - fonts.width(head_right, bold, 8) - 12

    class ReportCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            _fixed(self)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for number, state in enumerate(self._pages, start=1):
                self.__dict__.update(state)
                self._frame(number, total)
                super().showPage()
            super().save()

        def _frame(self, number, total):
            width, height = PAGE
            self.saveState()
            self.setFillColorRGB(0, 0, 0)
            self.setFont(regular, 8)
            self.drawString(MARGIN, height - MARGIN / 2, fitted(head_left, regular, 8, room))
            self.setFont(bold, 8)
            self.drawRightString(width - MARGIN, height - MARGIN / 2, head_right)
            self.setStrokeColorRGB(0.6, 0.6, 0.6)
            self.setLineWidth(0.5)
            self.line(MARGIN, height - MARGIN / 2 - 4, width - MARGIN, height - MARGIN / 2 - 4)
            self.line(MARGIN, MARGIN / 2 + 10, width - MARGIN, MARGIN / 2 + 10)
            self.setFont(regular, 8)
            self.drawString(MARGIN, MARGIN / 2, foot)
            self.drawRightString(width - MARGIN, MARGIN / 2, f"Page {number} of {total}")
            self.restoreState()

    return ReportCanvas


def render(content, release):
    """The PDF (bytes) of a version: `content` its frozen copy, `release` its release's details
    (code, number, kind, released_at, released_by, replaces). Raises ReportTooLarge when it would
    be larger than models.MAX_PDF_BYTES."""
    output = io.BytesIO()
    with pdf_settings.pinned():
        styles = _styles()
        document = SimpleDocTemplate(
            output,
            pagesize=PAGE,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=MARGIN,
            bottomMargin=MARGIN,
            title=f"Report {release['code']}",
            author="",
            subject="",
            creator="OpenBGA Veterinary LIMS",
            invariant=1,
            pageCompression=1,
        )
        story = _story(content, release, styles, document.width)
        document.build(story, canvasmaker=_page_canvas(content, release))
    data = output.getvalue()
    if len(data) > MAX_PDF_BYTES:
        raise ReportTooLarge
    return data
