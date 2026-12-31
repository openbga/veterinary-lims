"""Upload limits, from settings with defaults. The frame caps a whole request body at
MAX_REQUEST_BODY_BYTES (12 MiB by default): raise it together with these."""

from django.conf import settings
from django.utils.translation import gettext

MiB = 1024 * 1024
# Hard ceiling in the database (check constraint); settings may lower the limit, not exceed it.
CEILING_BYTES = 50 * MiB


def max_file_bytes():
    return min(int(getattr(settings, "ATTACHMENT_MAX_FILE_BYTES", 10 * MiB)), CEILING_BYTES)


def max_entry_bytes():
    return int(getattr(settings, "ATTACHMENT_MAX_ENTRY_BYTES", 10 * MiB))


def max_files():
    return int(getattr(settings, "ATTACHMENT_MAX_FILES", 5))


def human_size(size):
    if size < 1024:
        return f"{size} bytes"
    if size < MiB:
        return f"{size / 1024:.0f} KB"
    return f"{size / MiB:.1f} MB"


def size_in_words(size):
    """human_size in the person's language (core.language), for the file picker's own text. Records,
    and messages on a page in English, keep human_size like the sentence around it."""
    return worded_size(human_size(size))


def worded_size(shown):
    """A size human_size wrote, in the person's language: a refusal carries it as `shown`."""
    number, unit = shown.split(" ")
    words = {
        "bytes": gettext("%(size)s bytes"),
        "KB": gettext("%(size)s KB"),
        "MB": gettext("%(size)s MB"),
    }
    return words[unit] % {"size": number}
