"""Turn one inspected image into a bounded, metadata-free copy for review and print."""

import hashlib
import io

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps

from attachments.inspection import KINDS

MAX_SOURCE_PIXELS = 16_000_000
MAX_EDGE = 1200
MAX_BYTES = 768 * 1024
MAX_SELECTED = 12  # per accession, so the report has at most 9 MiB of JPEG data
MAX_FILES = 20  # active files per order


def rendition(attachment, data):
    """Use the type found on reinspection. Copy only pixels onto a new white canvas.

    Keep the orientation the photographer intended and flatten transparency. Preview,
    review and PDF use these exact JPEG bytes, even across changes of the encoder.
    """
    kind = KINDS[attachment.extension]
    if kind.check != "image":
        return {}
    try:
        with Image.open(io.BytesIO(data), formats=(kind.image_format,)) as source:
            if getattr(source, "n_frames", 1) != 1:
                raise ValidationError("Choose a still image with one frame or page.")
            if source.width * source.height > MAX_SOURCE_PIXELS:
                raise ValidationError("Choose an image of at most 16 million pixels.")
            if source.mode in ("I", "F"):
                raise ValidationError(
                    "Choose an 8-bit image or unsigned 16-bit grayscale. "
                    "Signed, 32-bit and floating-point images cannot be printed."
                )
            image = source
            if "transparency" in source.info:
                if source.mode.startswith("I;16"):
                    raise ValidationError(
                        "For a transparent grayscale image, choose an 8-bit copy."
                    )
                # Apply a colour key before resizing blends it with nearby pixels.
                image = source.convert("RGBA")
            image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            oriented = ImageOps.exif_transpose(image)
            if oriented.mode.startswith("I;16"):
                # Pillow's direct conversion clips all levels above 255 to white.
                # Map the full unsigned range to 0..255 with nearest rounding.
                oriented = oriented.convert("I").point(lambda x: x * (1 / 257) + 0.5).convert("L")
            pixels = oriented.convert("RGBA")
            clean = Image.new("RGB", pixels.size, "white")
            clean.paste(pixels, mask=pixels.getchannel("A"))
        while True:
            encoded = io.BytesIO()
            clean.save(encoded, format="JPEG", quality=92, subsampling=0)
            if encoded.tell() <= MAX_BYTES:
                break
            clean.thumbnail(
                (max(1, clean.width * 3 // 4), max(1, clean.height * 3 // 4)),
                Image.Resampling.LANCZOS,
            )
    except (
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        OverflowError,
        Image.DecompressionBombError,
    ) as exc:
        raise ValidationError(
            "The image could not be prepared for printing. Choose another file."
        ) from exc
    jpeg = encoded.getvalue()
    return {
        "rendition": jpeg,
        "sha256": hashlib.sha256(jpeg).hexdigest(),
        "width": clean.width,
        "height": clean.height,
    }
