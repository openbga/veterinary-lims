"""Reads of attachment metadata for host pages. Bytes are never loaded here."""

from .models import Attachment
from .owners import label_of

LIST_FIELDS = (
    "id",
    "owner_type",
    "owner_id",
    "original_name",
    "extension",
    "content_type",
    "size",
    "scan_status",
    "uploaded_at",
    "withdrawn_at",
    "withdrawal_reason",
)


def metadata():
    """Attachments with only the columns a list shows (the bytes are in another table anyway)."""
    return Attachment.objects.only(*LIST_FIELDS).order_by("pk")


def files_of(owner):
    """The files of one record, oldest first. The caller has decided the reader may open it."""
    return metadata().filter(owner_type=label_of(owner), owner_id=str(owner.pk))


def prefetch_files(owners):
    """Batch the file lists for already authorized records in a page's current snapshot.
    Store only metadata on these instances. The template still applies the audience's
    withdrawal rules and every download independently checks access."""
    by_kind = {}
    for owner in owners:
        records = by_kind.setdefault(label_of(owner), {})
        owner._vr_file_metadata = records.setdefault(str(owner.pk), [])
    for label, records in by_kind.items():
        for item in metadata().filter(owner_type=label, owner_id__in=records):
            records[item.owner_id].append(item)
