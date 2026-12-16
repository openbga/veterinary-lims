"""Only invented diagrams. Exercise the same intake and pixel conversion as an upload."""

import hashlib
import io

import pytest
from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw, PngImagePlugin

from attachments.inspection import inspect_bytes
from results import order_image_rendering as rendering

PRIVATE = "Internal synthetic file note"


def diagram(fmt="PNG", *, size=(320, 160), **options):
    image = Image.new("RGBA" if fmt == "PNG" else "RGB", size, "white")
    pen = ImageDraw.Draw(image)
    pen.rectangle((20, 40, 100, 120), fill="royalblue")
    pen.ellipse((180, 40, 260, 120), fill="goldenrod")
    if fmt == "PNG":
        image.putpixel((1, 1), (10, 10, 10, 0))
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", PRIVATE)
        options["pnginfo"] = info
    out = io.BytesIO()
    image.save(out, format=fmt, **options)
    return out.getvalue()


def inspected(fmt="PNG", **options):
    return inspect_bytes(f"staff-diagram.{fmt.lower()}", diagram(fmt, **options))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF", "TIFF"])
def test_only_pixels_pass_to_a_print_copy(fmt):
    source = inspected(fmt)
    printed = rendering.rendition(source, source.data)
    assert printed["sha256"] == hashlib.sha256(printed["rendition"]).hexdigest()
    if fmt == "PNG":
        assert PRIVATE.encode() in source.data
    assert PRIVATE.encode() not in printed["rendition"]
    with Image.open(io.BytesIO(printed["rendition"])) as image:
        assert image.format == "JPEG"
        assert image.size == (320, 160) and not image.getexif()
        assert min(image.getpixel((1, 1))) > 240
        assert image.getpixel((60, 80))[2] > image.getpixel((60, 80))[0]


def test_orientation_is_applied_without_transferring_exif():
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = PRIVATE
    source = inspected("JPEG", size=(2400, 600), exif=exif)
    printed = rendering.rendition(source, source.data)
    assert PRIVATE.encode() not in printed["rendition"]
    assert (printed["width"], printed["height"]) == (300, 1200)


@pytest.mark.parametrize("fmt", ["PNG", "TIFF"])
def test_unsigned_16_bit_grayscale_scales_the_whole_range(fmt):
    row = b"\x00\x20" * 64 + b"\x00\xc0" * 64
    bands = Image.frombytes("I;16", (128, 64), row * 64)
    out = io.BytesIO()
    bands.save(out, format=fmt)
    source = inspect_bytes(f"bands.{fmt.lower()}", out.getvalue())
    copy = rendering.rendition(source, source.data)
    with Image.open(io.BytesIO(copy["rendition"])) as result:
        assert result.getpixel((20, 20)) == pytest.approx((32, 32, 32), abs=1)
        assert result.getpixel((90, 20)) == pytest.approx((191, 191, 191), abs=1)


@pytest.mark.parametrize("mode", ["I", "F"])
def test_integer_and_float_tiff_are_declined_before_a_print_copy_is_saved(mode):
    out = io.BytesIO()
    Image.new(mode, (80, 40), 480).save(out, format="TIFF")
    source = inspect_bytes("grid.tiff", out.getvalue())
    with pytest.raises(ValidationError, match="unsigned 16-bit grayscale"):
        rendering.rendition(source, source.data)


def test_transparent_16_bit_grayscale_is_refused_before_hidden_pixels_can_print():
    out = io.BytesIO()
    Image.new("I;16", (80, 40), 8192).save(out, format="PNG", transparency=8192)
    source = inspect_bytes("grid.png", out.getvalue())
    with pytest.raises(ValidationError, match="transparent grayscale"):
        rendering.rendition(source, source.data)


@pytest.mark.parametrize("fmt", ["GIF", "TIFF", "PNG", "WEBP"])
def test_no_second_page_or_animation(fmt):
    other = Image.new("RGB", (320, 160), "green")
    source = inspected(fmt, save_all=True, append_images=[other])
    with pytest.raises(ValidationError, match="still image"):
        rendering.rendition(source, source.data)


def test_pixels_and_output_bytes_are_bounded(monkeypatch):
    source = inspected(size=(1400, 900))
    monkeypatch.setattr(rendering, "MAX_SOURCE_PIXELS", 100_000)
    with pytest.raises(ValidationError, match="million pixels"):
        rendering.rendition(source, source.data)
    monkeypatch.setattr(rendering, "MAX_SOURCE_PIXELS", 2_000_000)
    monkeypatch.setattr(rendering, "MAX_BYTES", 4000)
    result = rendering.rendition(source, source.data)
    assert len(result["rendition"]) <= 4000 and result["width"] < rendering.MAX_EDGE
