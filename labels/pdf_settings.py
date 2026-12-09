"""ReportLab's settings that change the bytes of a label PDF, pinned for the labels app.

ReportLab reads its settings (reportlab.rl_config) from rl_settings, a host's reportlab_settings
module and RL_* environment variables when it is imported. Some are read while a PDF is written,
some when a font is registered (ttfAsciiReadable: labels.fonts also passes it), and one when
ReportLab's font data is imported (std14Embed, kept by reportlab.pdfbase._fontdata.standardFonts).
labels.fonts imports this module before it registers a font, so the labels app's PDFs never see a
host's value; each drawing (labels.render.pdf) pins them again under PINNING. Nothing else in the
project uses ReportLab, so the values stay pinned for the process.
"""

import threading
from contextlib import contextmanager

from reportlab import rl_config
from reportlab.pdfbase import _fontdata

# ReportLab 5's defaults, with the invariant mode on and the standard fonts never embedded.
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
    "std14Embed": 0,
}
PINNING = threading.Lock()


def pin():
    """Set every setting of PINNED, and the standard fonts' embedding ReportLab took from
    std14Embed when its font data was imported."""
    for name, value in PINNED.items():
        setattr(rl_config, name, list(value) if isinstance(value, list) else value)
    _fontdata.standardFonts.__embed__ = bool(PINNED["std14Embed"])


@contextmanager
def pinned():
    """PINNED set again for one drawing, under PINNING."""
    with PINNING:
        pin()
        yield


pin()
