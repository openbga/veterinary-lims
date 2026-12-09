"""The font the labels are drawn in, and which text it can draw.

Labels use DejaVu Sans Condensed (regular for the animal and the specimen type, bold for the
identifier), vendored in labels/fonts with its licence and embedded in each PDF as a subset of the
glyphs used. It covers Latin with its accents and extensions, Greek, Cyrillic, Armenian and
Georgian, among others.

`drawable` is the one rule every path uses to decide whether a text can be printed as written: each
character, after Unicode NFC composition, must be in the font and be drawn left to right on its own
(the PDF is laid out without bidirectional reordering or contextual shaping). A text written in a
right-to-left script (Hebrew, Arabic), in a script the font lacks (Chinese, Japanese, Korean, the
Indic scripts, Thai), holding an invisible formatting or control character (every default-ignorable
code point of Unicode included: joiners, variation selectors, the combining grapheme joiner), or a
combining mark with no letter before it to sit on is not drawable: the label prints the record's
own code in its place (labels.content), and the print page says so before anything is printed.
Nothing is drawn as an empty box or a question mark, and nothing invisible is printed as if it
were not there.
"""

import functools
import unicodedata
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from . import pdf_settings  # pins ReportLab's settings before a font is registered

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
# Unicode's Default_Ignorable_Code_Point (DerivedCoreProperties.txt, Unicode 16.0): characters a
# renderer shows as nothing. Some are not of the categories above (U+034F and the variation
# selectors are Mn, U+115F, U+1160, U+3164 and U+FFA0 are Lo).
DEFAULT_IGNORABLE = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
COMBINING = frozenset(("Mn", "Mc", "Me"))


def ignorable(character):
    """Whether `character` is a default-ignorable code point (drawn as nothing)."""
    code = ord(character)
    return any(first <= code <= last for first, last in DEFAULT_IGNORABLE)


@functools.cache
def register():
    """Register the two faces with ReportLab once; returns their names."""
    for name, filename in FILES.items():
        asciireadable = pdf_settings.PINNED["ttfAsciiReadable"]
        font = TTFont(name, str(FONT_DIR / filename), asciiReadable=asciireadable)
        pdfmetrics.registerFont(font)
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
    previous = None
    for character in composed(text):
        if ord(character) not in covered or ignorable(character):
            return False
        category = unicodedata.category(character)
        if category in NOT_DRAWN:
            return False
        if unicodedata.bidirectional(character) in NOT_LEFT_TO_RIGHT:
            return False
        # A combining mark sits on the letter before it; with none (at the start, or after a
        # space) it is drawn outside any letter's box.
        if category in COMBINING and (previous is None or previous.isspace()):
            return False
        previous = character
    return True


def width(text, face, size):
    """The width of `text` in points at `size` points."""
    register()
    return pdfmetrics.stringWidth(composed(text), face, size)
