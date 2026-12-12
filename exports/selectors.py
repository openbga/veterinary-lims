"""Administrator reads. Callers check the account in the same reading."""

from django.db.models import Exists, OuterRef, Subquery

from reports.models import ReportVersion

from .models import Dispatch, Target


def current_targets():
    newer = Target.objects.filter(code=OuterRef("code"), revision__gt=OuterRef("revision"))
    return Target.objects.filter(~Exists(newer))


def dispatches():
    """The latest version ID and code flag a replacement even on earlier dispatches.
    Never pull report contents, either file or the PDF into the list.
    """
    later = ReportVersion.objects.filter(
        accession_id=OuterRef("export__version__accession_id"),
        number__gt=OuterRef("export__version__number"),
    ).order_by("-number")
    return (
        Dispatch.objects.select_related("export__target", "export__version", "receipt")
        .defer(
            "export__payload",
            "export__maps",
            "export__version__pdf",
            "export__version__content",
            "export__version__release",
        )
        .annotate(
            replaced_by_id=Subquery(later.values("id")[:1]),
            replaced_by_code=Subquery(later.values("code")[:1]),
        )
    )
