"""How one label fills the label stock.

Every label is one page of exactly the laboratory's label size (labels.models.LabelSettings),
landscape, with a margin of 1.5 mm where thermal printers may not print:

- along the bottom, the Code 128 barcode (ISO/IEC 15417) of the specimen identifier, as wide as
  the label allows with its quiet zone of ten modules on each side, each module two or three dots
  of a 203 dpi printer wide (0.25 or 0.375 mm);
- above it on the left, the QR code (ISO/IEC 18004) of the identifier, as tall as the space left
  (at most 42 % of the width), with its quiet zone of four modules, each module a whole number of
  those dots, two at least (0.25 mm);

Both codes are laid on the dot grid of a 203 dpi printer (DOT), measured from the label's left and
top edges, so that every module prints the same whole number of dots: a module of a fraction of a
dot prints some bars a dot wider than others, which a scanner may not read. The project's tests
read both codes back at 203 dpi on the smallest label size the settings accept. That is no
statement about a laboratory's own printer and scanner, which it tests before use.
- beside the QR code, the identifier in bold, then the animal and the specimen type, at the largest
  size from 4.5 to 9 points at which every line fits; the animal and the type wrap onto more lines
  when they are long, and the identifier never wraps.

Nothing is cut: a label whose codes would print too small to read, or whose text does not fit even
at the smallest size, is refused (LabelTooSmall) and the laboratory chooses a larger label size.

Both codes hold the specimen identifier only (labels.content): never a person's name and never an
address into the system. The ports this follows draw the Code 128 with python-barcode and the QR
code with segno; here both are drawn as filled rectangles in the PDF (labels.render).
"""

import math
from dataclasses import dataclass
from decimal import Decimal

import segno
from barcode import Code128

from . import fonts

MM = 72 / 25.4  # points in a millimetre
# One dot of a 203 dpi label printer, the coarsest in common use, in millimetres. Both codes are
# drawn in whole dots of it, each module's edges on its dot grid from the label's left and top
# edges, so a 203 dpi printer prints every module the same width; a finer printer prints each a
# whole number of its own dots, or within one of it.
DOT = 25.4 / 203
EPSILON = 1e-9
MARGIN = 1.5
GAP = 1.0
BAR_QUIET = 10  # modules of light margin each side of a Code 128 symbol
BAR_MODULE = (0.25, 0.38)  # millimetres: two or three dots
BAR_SHARE, BAR_HEIGHT = 0.28, (5.0, 12.0)  # share of the label's height; millimetres
QR_QUIET = 4  # modules of light margin around a QR code
QR_MODULE_MIN = 0.25  # millimetres: two dots at least
QR_SHARE = 0.42  # at most this share of the width
FONT_PT = (4.5, 9.0)  # smallest and largest text, in points
FONT_STEP = 0.25
IDENTIFIER_EXTRA = 2.0  # points larger than the other lines, at most IDENTIFIER_MAX
IDENTIFIER_MAX = 11.0
LEADING = 1.18
LARGER = "Choose a larger label size."
# The identifier a label size must hold to be saved, of the usual shape (accessions.numbering): the
# laboratory's prefix (none, or up to four capital letters), the year, a six-digit sequence and a
# specimen place up to 99. SAMPLE_IDENTIFIER has a four-letter prefix. A longer identifier (a place
# of 100 or more, a longer sequence) is refused when printed if its codes do not fit (fit).
SAMPLE_REST = "26-000123-99"
SAMPLE_IDENTIFIER = f"WXYZ{SAMPLE_REST}"


class LabelTooSmall(Exception):
    """A label's codes or text do not fit the label size. `identifier` is the label's identifier
    when the message names it (`template` holds `{identifier}` where it does), so that a page may
    name the specimen as it shows it (labels.services: a demonstration specimen with its label)."""

    def __init__(self, template, identifier=None):
        self.template, self.identifier = template, identifier
        super().__init__(self.naming(identifier))

    def naming(self, shown):
        """The message, naming the identifier as `shown`."""
        if self.identifier is None:
            return self.template
        return self.template.replace("{identifier}", shown)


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


def _dots(low, high):
    """The whole numbers of printer dots (DOT) a module from `low` to `high` mm may be, largest
    first."""
    first = math.ceil(low / DOT - EPSILON)
    last = math.floor(high / DOT + EPSILON)
    return list(range(last, first - 1, -1))


def _on_grid(mm):
    """`mm` moved up to the next edge of a printer dot."""
    return math.ceil(mm / DOT - EPSILON) * DOT


def plan(stock, code):
    """The Plan of a label of `code` on `stock`; LabelTooSmall when either code would print too
    small to read."""
    width, height = float(stock.width), float(stock.height)
    inner = width - 2 * MARGIN
    bars = bar_modules(code)
    # The Code 128: the widest module of whole dots that fits with its quiet zones inside the
    # margins, its first bar on a dot's edge, centred to a dot.
    for dots in _dots(*BAR_MODULE):
        bar_module = dots * DOT
        quiet = BAR_QUIET * bar_module
        lowest = _on_grid(MARGIN + quiet)
        highest = width - MARGIN - quiet - len(bars) * bar_module
        if lowest <= highest + EPSILON:
            bar_x = lowest + math.floor((highest - lowest) / 2 / DOT + EPSILON) * DOT
            break
    else:
        raise LabelTooSmall(
            "The barcode of {identifier} would print too small to read on a "
            f"{stock.text} label. {LARGER}",
            code,
        )
    bar_height = min(max(height * BAR_SHARE, BAR_HEIGHT[0]), BAR_HEIGHT[1])
    top = height - 2 * MARGIN - bar_height - GAP  # the QR code's room, quiet zone included
    matrix = qr_matrix(code)
    count = len(matrix)
    # The QR code: the largest module of whole dots whose symbol, its first module on a dot's edge
    # from the left and from the top, keeps its quiet zone inside the margins and its room.
    for dots in _dots(QR_MODULE_MIN, max(QR_MODULE_MIN, min(top, inner * QR_SHARE) / (count + 8))):
        qr_module = dots * DOT
        quiet = QR_QUIET * qr_module
        qr_x = _on_grid(MARGIN + quiet)
        from_top = _on_grid(MARGIN + quiet)
        if (
            from_top + (count * qr_module) + quiet <= MARGIN + top + EPSILON
            and qr_x + (count * qr_module) + quiet <= MARGIN + inner * QR_SHARE + EPSILON
        ):
            break
    else:
        raise LabelTooSmall(
            "The QR code of {identifier} would print too small to read on a "
            f"{stock.text} label. {LARGER}",
            code,
        )
    text_x = qr_x + (count * qr_module) + quiet + GAP
    return Plan(
        width=width,
        height=height,
        bars=bars,
        bar_x=bar_x,
        bar_y=MARGIN,
        bar_module=bar_module,
        bar_height=bar_height,
        qr=matrix,
        qr_x=qr_x,
        qr_top=height - from_top,
        qr_module=qr_module,
        text_x=text_x,
        text_top=height - MARGIN,
        text_width=width - MARGIN - text_x,
        text_height=top,
    )


def sizes():
    """Every size the text may take, largest first."""
    count = round((FONT_PT[1] - FONT_PT[0]) / FONT_STEP)
    return [FONT_PT[1] - FONT_STEP * step for step in range(count + 1)]


def wrap(text, face, size, limit):
    """`text` in lines no wider than `limit` points: broken at ordinary spaces (a run of them is
    one space, as the print page shows it), and a word wider than a line broken between
    characters. Any other space (an em space, a no-break space) is part of its word and printed as
    written, as the page shows it."""
    lines, line = [], ""
    for word in (part for part in fonts.composed(text).split(" ") if part):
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
        "The text of the label of {identifier} does not fit the label size even in the "
        f"smallest letters. {LARGER}",
        identifier,
    )


def sample_identifier(prefix=""):
    """The identifier of the usual shape with `prefix` that a label size must hold (SAMPLE_REST)."""
    return f"{prefix}{SAMPLE_REST}"


def check_stock(stock, prefix=""):
    """Refuse a label size on which the label of an identifier of the usual shape with `prefix`
    (sample_identifier) would not fit (the codes, and the identifier's own line)."""
    sample = sample_identifier(prefix)
    fit(plan(stock, sample), sample, ())
