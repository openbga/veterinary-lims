"""Independent raster and byte-level checks for the specimen-label rulings."""

import math
import os
import subprocess
import sys
from decimal import Decimal
from hashlib import sha256

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest
import zxingcpp

from labels import fonts
from labels.content import LabelContent
from labels.layout import LabelTooSmall, Stock, check_stock
from labels.render import pdf


@pytest.mark.parametrize(("prefix", "width"), [("", "47.1"), ("WXYZ", "58.1")])
def test_minimum_stock_decodes_the_review_sample_with_pdfium_and_zxing(prefix, width):
    size = Stock(Decimal(width), Decimal("16.3"))
    check_stock(size, prefix)
    with pytest.raises(LabelTooSmall):
        check_stock(Stock(size.width - Decimal("0.1"), size.height), prefix)
    with pytest.raises(LabelTooSmall):
        check_stock(Stock(size.width, size.height - Decimal("0.1")), prefix)

    code = prefix + "26-000123-99"
    with pdfium.PdfDocument(pdf([LabelContent(1, code, "A", "S")], size)) as document:
        pixels = document[0].render(scale=203 / 72).to_pil()
        result = {(item.format.name, item.bytes) for item in zxingcpp.read_barcodes(pixels)}
    assert result == {("Code128", code.encode()), ("QRCode", code.encode())}


@pytest.mark.parametrize(("width", "height"), [("47.1", "16.3"), ("50.8", "25.4")])
def test_accepted_letters_and_combining_marks_leave_both_code_quiet_zones_clear(width, height):
    animal = "i\u0483 · AN-000901"
    specimen_type = "j\u0338\u0329"
    assert fonts.drawable(animal) and fonts.drawable(specimen_type)
    label = LabelContent(1, "26-000123-99", animal, specimen_type)
    size = Stock(Decimal(width), Decimal(height))
    with pdfium.PdfDocument(pdf([label], size)) as document:
        page = document[0]
        # Measure the actual code symbols in PDF points. The bars all sit at the bottom
        # of the page; each dark QR module above them is a separate square.
        paths = list(page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]))
        bounds = [path.get_bounds() for path in paths]
        base = min(box[1] for box in bounds)
        bars = [box for box in bounds if box[1] == base]
        dots = [box for box in bounds if box[1] > base]
        assert len(bars) > 20 and len(dots) > 100
        bar_module = min(right - left for left, _, right, _ in bars)
        qr_module = min(right - left for left, _, right, _ in dots)

        # Suppress just the symbol ink for this measurement. Any remaining ink in
        # either expanded box comes from text, even on the boundary of a symbol.
        for path in paths:
            assert raw.FPDFPageObj_SetIsActive(path, False)
        pixels = page.render(scale=600 / 72).to_pil().convert("L")
        assert pixels.getextrema() == (0, 255)
        for boxes, horizontal, vertical in (
            (bars, 10 * bar_module, 0),
            (dots, 4 * qr_module, 4 * qr_module),
        ):
            left = min(box[0] for box in boxes) - horizontal
            bottom = min(box[1] for box in boxes) - vertical
            right = max(box[2] for box in boxes) + horizontal
            top = max(box[3] for box in boxes) + vertical
            xscale, yscale = pixels.width / page.get_width(), pixels.height / page.get_height()
            area = (
                math.ceil(left * xscale),
                math.ceil((page.get_height() - top) * yscale),
                math.floor(right * xscale),
                math.floor((page.get_height() - bottom) * yscale),
            )
            assert pixels.crop(area).getextrema() == (255, 255), area


def test_label_bytes_are_independent_of_host_reportlab_stream_setting():
    program = """
import sys
from decimal import Decimal
from labels.content import LabelContent
from labels.layout import Stock
from labels.render import pdf
label = LabelContent(1, "26-000123-1", "Clover", "Serum")
sys.stdout.buffer.write(pdf([label], Stock(Decimal("50.8"), Decimal("25.4"))))
"""
    outputs = []
    for option in ("0", "1"):
        environment = dict(os.environ, RL_useA85=option, SOURCE_DATE_EPOCH="1700000000")
        data = subprocess.check_output([sys.executable, "-c", program], env=environment)
        with pdfium.PdfDocument(data) as document:
            assert document[0].get_textpage().get_text_range().splitlines() == [
                "26-000123-1",
                "Clover",
                "Serum",
            ]
        outputs.append((len(data), sha256(data).hexdigest()))
    assert outputs[0] == outputs[1], outputs
