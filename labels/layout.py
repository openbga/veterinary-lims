"""How one label fills the label stock.

Every label is one page of exactly the laboratory's label size (labels.models.LabelSettings),
landscape, with a margin of 1.5 mm where thermal printers may not print:

- along the bottom, the Code 128 barcode (ISO/IEC 15417) of the specimen identifier, as wide as
  the label allows with its quiet zone of ten modules on each side, each module from 0.19 to
  0.38 mm wide;
- above it on the left, the QR code (ISO/IEC 18004) of the identifier, as tall as the space left
  (at most 42 % of the width), with its quiet zone of four modules, each module at least 0.25 mm
  (two dots of a 203 dpi printer);
- beside the QR code, the identifier in bold, then the animal and the specimen type, at the largest
  size from 4.5 to 9 points at which every line fits; the animal and the type wrap onto more lines
  when they are long, and the identifier never wraps.

Nothing is cut: a label whose codes would print too small to read, or whose text does not fit even
at the smallest size, is refused (LabelTooSmall) and the laboratory chooses a larger label size.

Both codes hold the specimen identifier only (labels.content): never a person's name and never an
address into the system. The ports this follows draw the Code 128 with python-barcode and the QR
code with segno; here both are drawn as filled rectangles in the PDF (labels.render).
"""

from dataclasses import dataclass
from decimal import Decimal

import segno
from barcode import Code128

from . import fonts

MM = 72 / 25.4  # points in a millimetre
MARGIN = 1.5
GAP = 1.0
BAR_QUIET = 10  # modules of light margin each side of a Code 128 symbol
BAR_MODULE = (0.19, 0.38)  # millimetres
BAR_SHARE, BAR_HEIGHT = 0.28, (5.0, 12.0)  # share of the label's height; millimetres
QR_QUIET = 4  # modules of light margin around a QR code
QR_MODULE_MIN = 0.25  # millimetres
QR_SHARE = 0.42  # at most this share of the width
FONT_PT = (4.5, 9.0)  # smallest and largest text, in points
FONT_STEP = 0.25
IDENTIFIER_EXTRA = 2.0  # points larger than the other lines, at most IDENTIFIER_MAX
IDENTIFIER_MAX = 11.0
LEADING = 1.18
LARGER = "Choose a larger label size."
# The longest identifier a label size must hold to be saved: a four-letter prefix, the year, a
# six-digit sequence and a two-digit place (accessions.numbering).
SAMPLE_IDENTIFIER = "WXYZ26-000123-99"


class LabelTooSmall(Exception):
    """A label's codes or text do not fit the label size."""


@dataclass(frozen=True)
class Stock:
    width: Decimal
    height: Decimal

    @property
    def text(self):
        return f"{self.width.normalize():f} × {self.height.normalize():f} mm"


def check_identifier(code):
    """The identifier as both codes hold it: 1 to 40 printable ASCII characters."""
    if not isinstance(code, str) or not 1 <= len(code) <= 40:
        raise LabelTooSmall("A label's identifier is 1 to 40 printable ASCII characters.")
    if not all(32 <= ord(character) <= 126 for character in code):
        raise LabelTooSmall("A label's identifier is 1 to 40 printable ASCII characters.")
    return code


def bar_modules(code):
    """The Code 128 symbol of `code` (start, data, check and stop characters) as a string of
    modules, '1' dark and '0' light, without its quiet zones."""
    return Code128(check_identifier(code)).build()[0]


def qr_matrix(code):
    """The QR code of `code` as rows of 0 (light) and 1 (dark), without its quiet zone: error
    correction level M, raised where that costs no extra size."""
    symbol = segno.make(check_identifier(code), error="m", micro=False)
    return tuple(tuple(1 if value else 0 for value in row) for row in symbol.matrix)


@dataclass(frozen=True)
class Plan:
    """Where everything goes on one label, in millimetres from the bottom left corner."""

    width: float
    height: float
    bars: str
    bar_x: float  # the first module, after the left quiet zone
    bar_y: float
    bar_module: float
    bar_height: float
    qr: tuple
    qr_x: float  # the first module, after the quiet zone
    qr_top: float  # the top edge of the first row of modules
    qr_module: float
    text_x: float
    text_top: float
    text_width: float
    text_height: float


def plan(stock, code):
    """The Plan of a label of `code` on `stock`; LabelTooSmall when either code would print too
    small to read."""
    width, height = float(stock.width), float(stock.height)
    inner = width - 2 * MARGIN
    bars = bar_modules(code)
    span = len(bars) + 2 * BAR_QUIET
    bar_module = min(BAR_MODULE[1], inner / span)
    if bar_module < BAR_MODULE[0]:
        raise LabelTooSmall(
            f"The barcode of {code} would print too small to read on a {stock.text} label. "
            f"{LARGER}"
        )
    bar_height = min(max(height * BAR_SHARE, BAR_HEIGHT[0]), BAR_HEIGHT[1])
    top = height - 2 * MARGIN - bar_height - GAP
    matrix = qr_matrix(code)
    side = min(top, inner * QR_SHARE)
    qr_module = side / (len(matrix) + 2 * QR_QUIET)
    if top <= 0 or qr_module < QR_MODULE_MIN:
        raise LabelTooSmall(
            f"The QR code of {code} would print too small to read on a {stock.text} label. "
            f"{LARGER}"
        )
    return Plan(
        width=width,
        height=height,
        bars=bars,
        bar_x=(width - span * bar_module) / 2 + BAR_QUIET * bar_module,
        bar_y=MARGIN,
        bar_module=bar_module,
        bar_height=bar_height,
        qr=matrix,
        qr_x=MARGIN + QR_QUIET * qr_module,
        qr_top=height - MARGIN - QR_QUIET * qr_module,
        qr_module=qr_module,
        text_x=MARGIN + side + GAP,
        text_top=height - MARGIN,
        text_width=inner - side - GAP,
        text_height=top,
    )


def sizes():
    """Every size the text may take, largest first."""
    count = round((FONT_PT[1] - FONT_PT[0]) / FONT_STEP)
    return [FONT_PT[1] - FONT_STEP * step for step in range(count + 1)]


def wrap(text, face, size, limit):
    """`text` in lines no wider than `limit` points: broken at spaces, and a word wider than a
    line broken between characters."""
    lines, line = [], ""
    for word in fonts.composed(text).split():
        candidate = f"{line} {word}" if line else word
        if fonts.width(candidate, face, size) <= limit:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = ""
        for character in word:
            if line and fonts.width(line + character, face, size) > limit:
                lines.append(line)
                line = ""
            line += character
    if line:
        lines.append(line)
    return lines


@dataclass(frozen=True)
class Text:
    """The text of one label as it is drawn: sizes in points, the detail lines wrapped."""

    identifier: str
    identifier_size: float
    size: float
    lines: tuple


def fit(label_plan, identifier, details):
    """The largest Text at which `identifier` (one line, bold) and `details` (each wrapped) fit
    beside the QR code; LabelTooSmall when they do not fit even at the smallest size."""
    regular, bold = fonts.register()
    limit = label_plan.text_width * MM
    room = label_plan.text_height * MM
    for size in sizes():
        identifier_size = min(size + IDENTIFIER_EXTRA, IDENTIFIER_MAX)
        if fonts.width(identifier, bold, identifier_size) > limit:
            continue
        lines = [line for detail in details for line in wrap(detail, regular, size, limit)]
        if identifier_size * LEADING + len(lines) * size * LEADING <= room:
            return Text(identifier, identifier_size, size, tuple(lines))
    raise LabelTooSmall(
        f"The text of the label of {identifier} does not fit the label size even in the "
        f"smallest letters. {LARGER}"
    )


def check_stock(stock):
    """Refuse a label size on which the labels of a long identifier would not fit (the codes, and
    the identifier's own line)."""
    fit(plan(stock, SAMPLE_IDENTIFIER), SAMPLE_IDENTIFIER, ())
