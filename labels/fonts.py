"""The font the labels are drawn in, and which text it can draw.

Labels use DejaVu Sans Condensed (regular for the animal and the specimen type, bold for the
identifier), vendored in labels/fonts with its licence and embedded in each PDF as a subset of the
glyphs used. It covers Latin with its accents and extensions, Greek, Cyrillic, Armenian and
Georgian, among others.

`drawable` is the one rule every path uses to decide whether a text can be printed as written: each
character, after Unicode NFC composition, must be in the font and be drawn left to right on its own
(the PDF is laid out without bidirectional reordering or contextual shaping). A text written in a
right-to-left script (Hebrew, Arabic), in a script the font lacks (Chinese, Japanese, Korean, the
Indic scripts, Thai), or holding an invisible formatting or control character is not drawable: the
label prints the record's own code in its place (labels.content), and the print page says so before
anything is printed. Nothing is drawn as an empty box or a question mark.
"""

import functools
import unicodedata
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

FONT_DIR = Path(__file__).resolve().parent / "fonts"
REGULAR = "LabelSans"
BOLD = "LabelSansBold"
FILES = {REGULAR: "DejaVuSansCondensed.ttf", BOLD: "DejaVuSansCondensed-Bold.ttf"}

# Bidirectional classes drawn right to left or that reorder text, and general categories that are
# invisible or not characters: none is drawn as written.
NOT_LEFT_TO_RIGHT = frozenset(
    ("R", "AL", "AN", "RLE", "RLO", "LRE", "LRO", "PDF", "RLI", "LRI", "FSI", "PDI")
)
NOT_DRAWN = frozenset(("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))


@functools.cache
def register():
    """Register the two faces with ReportLab once; returns their names."""
    for name, filename in FILES.items():
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))
    return REGULAR, BOLD


@functools.cache
def _covered(name):
    register()
    return frozenset(pdfmetrics.getFont(name).face.charToGlyph)


def composed(text):
    """`text` as it is drawn: NFC-composed, so a letter and its accent typed apart are one."""
    return unicodedata.normalize("NFC", text or "")


def drawable(text, *, face=REGULAR):
    """Whether every character of `text` is drawn as written in `face` (see the module)."""
    covered = _covered(face)
    for character in composed(text):
        if ord(character) not in covered:
            return False
        if unicodedata.category(character) in NOT_DRAWN:
            return False
        if unicodedata.bidirectional(character) in NOT_LEFT_TO_RIGHT:
            return False
    return True


def width(text, face, size):
    """The width of `text` in points at `size` points."""
    register()
    return pdfmetrics.stringWidth(composed(text), face, size)
