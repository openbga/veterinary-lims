"""Reads of label prints that pages share. These read; they check no role (the caller has checked
the reader)."""

from django.db.models import Count, F, Max, Sum

from core.models import AuditEvent

from .models import LabelPrint, PrintedSpecimen


def print_counts(specimen_ids):
    """{specimen id: (times printed, labels printed, last printed at)} for the specimens that have
    been printed; a specimen never printed is absent."""
    rows = (
        PrintedSpecimen.objects.filter(specimen_id__in=list(specimen_ids))
        .values("specimen_id")
        .annotate(
            times=Count("label_print_id"),
            labels=Sum(F("label_print__copies")),
            last=Max("label_print__printed_at"),
        )
    )
    return {row["specimen_id"]: (row["times"], row["labels"], row["last"]) for row in rows}


def accession_prints(accession_id, limit=None):
    """The prints of an accession, newest first, each with who printed it and its items in
    order, with their specimens."""
    prints = (
        LabelPrint.objects.filter(accession_id=accession_id)
        .select_related("printed_by")
        .prefetch_related("items__specimen")  # its identifier as shown (display_code)
        .order_by("-printed_at", "-pk")
    )
    return list(prints[:limit] if limit else prints)


def size_was_saved():
    """Whether anyone ever saved a label size, from the history (a labels.size_set event): until
    then the size is the default labels.0001 made, whatever its row's revision."""
    return AuditEvent.objects.filter(action="labels.size_set").exists()
