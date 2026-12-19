"""What the mapping and result file pages read. Every staff role reads them."""

from django.db.models import Count, F, OuterRef, Subquery
from django.urls import reverse

from accounts.roles import require_staff
from catalog.models import Test
from core.lists import ListQuery

from .forms import MappingFilter
from .models import ImportedValue, Mapping, ResultFile


def tests_with_mappings(user):
    """Every test, active or not, with the version, layout and date of its mapping in use."""
    require_staff(user)
    newest = Mapping.objects.filter(test=OuterRef("pk")).order_by("-version")
    return Test.objects.annotate(
        mapping_version=Subquery(newest.values("version")[:1]),
        mapping_shape=Subquery(newest.values("shape")[:1]),
        mapping_saved_at=Subquery(newest.values("created_at")[:1]),
    ).filter(mapping_version__isnull=False)


MAPPINGS = ListQuery(
    rows=tests_with_mappings,
    form_class=MappingFilter,
    search_fields=("code", "name"),
    filter_fields={},
)


def versions(test):
    """Every version of the test's mapping, the newest first, with its lines."""
    return list(
        Mapping.objects.filter(test=test)
        .select_related("created_by")
        .prefetch_related("lines__component")
        .order_by("-version")
    )


def files_of_run(run):
    return list(
        ResultFile.objects.filter(run=run)
        .select_related("imported_by", "mapping")
        .annotate(value_count=Count("values"))
        .order_by("-imported_at", "-pk")
    )


def imported_values(result_file):
    return list(
        ImportedValue.objects.filter(file=result_file)
        .select_related("order__specimen", "order__accession", "component", "revision__result")
        .order_by("row", "pk")
    )


def origins(order):
    """The lines of `order` whose current value a result file set: {component id: (label, url)}
    (results.origins)."""
    rows = ImportedValue.objects.filter(
        order=order, revision__number=F("revision__result__revision")
    ).select_related("file")
    return {
        value.component_id: (
            f"From {value.file.original_name}, row {value.row}",
            reverse("imports:file", args=[value.file_id]),
        )
        for value in rows
    }
